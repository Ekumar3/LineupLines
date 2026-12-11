# [lineuplines.com](https://lineuplines.com)

A fantasy football assistant for [Sleeper](https://sleeper.com) leagues, in two
halves. The **draft helper** follows a live draft and tells new drafters who to
take next, with ADP and positional-tier data underneath. The **in-season
assistant** projects each player's week, grades offensive-line against
defensive-line matchups, and recommends a lineup and waiver moves for a real
Sleeper roster.

## What it does

**Draft helper**

- **Follows a live draft.** Enter a Sleeper username, pick an active draft, and
  the board updates as picks come in over server-sent events.
- **Flags value and reach.** Every pick is compared to average draft position.
  A player taken later than their ADP is value; earlier is a reach.
- **Ranks available players** by tier or by ADP, and shows the best available
  player at each position.
- **Tracks your roster.** Shows what you've drafted and what you still need.

The API still exposes Value Over Replacement endpoints
(`/api/v1/draft/{draft_id}/vor`), but the current UI no longer shows VOR.

**In-season assistant**

- **Start/sit.** Picks the highest-scoring legal lineup for your league's
  roster slots (flex, superflex, and so on), using each player's projected
  points for the week. Bye-week, OUT, DOUBTFUL, IR, and taxi players are
  excluded.
- **Explains each projection.** Every number can be broken into recent form,
  the opponent-defense adjustment, and the Vegas game-environment adjustment.
- **Matchup grades.** Each team's offensive line and each opposing defensive
  front get a 0-100 grade, and the game is labeled Favorable, Neutral, or Tough.
  The label is informational. It is not an input to the projection.
- **Waiver recommendations.** Ranks free agents by projected points, adds
  Sleeper's trending-add counts, and suggests drop/add pairs that gain points.
- **Freshness indicator.** The lineup page shows when the projection and the
  Vegas lines were last updated, and reloads when new data lands.

## Architecture

```mermaid
flowchart LR
    DS[DraftSharks<br/>rankings] --> AF[Airflow DAG<br/>daily ADP scrape]
    AF --> S3[(S3<br/>ADP, marts,<br/>projections)]
    SL[Sleeper API<br/>players, rosters] --> API
    S3 --> API[FastAPI<br/>ECS Fargate]
    NV[nflverse<br/>play-by-play] --> GHA[GitHub Actions<br/>weekly refresh]
    OD[The Odds API<br/>Vegas lines] --> GHA
    GHA -->|dbt + projections| S3
    API --> CF[CloudFront]
    UI[React SPA<br/>S3] --> CF
    CF --> USER([Browser])
```

The API runs as a container on ECS Fargate behind an Application Load Balancer.
The React app is a static build in S3, and CloudFront sits in front of both,
serving the SPA from the bucket and routing `/api/*` and `/health` to the load
balancer. Analytics events go to DynamoDB, user feedback goes out through SES,
and player, ADP, and in-season data live in S3.

There is no relational database. Nothing in the app needs one, so adding
Postgres would have meant paying for and maintaining a service that stores what
a few JSON documents and parquet files already hold.

Live drafts stream over SSE, which took some infrastructure care: the ALB idle
timeout is raised to an hour and CloudFront compression is disabled on the API
behaviors, since buffering breaks a streaming response.

## In-season pipeline

The in-season half is kept separate from the draft helper. Its routes all live
under `/api/v1/in-season/`, its services are in `src/services/`, and nothing in
the draft path reads its data. It has three layers, and the handoff between
each is a parquet file.

```mermaid
flowchart LR
    NFL[nflverse<br/>play-by-play, stats,<br/>snaps, schedules] -->|ingest_nflverse.py| RAW[data/raw<br/>parquet]
    RAW --> DBT[dbt-duckdb<br/>staging, intermediate, marts]
    DBT -->|marts parquet| PY[Python<br/>projections, lineup solver]
    ODDS[Vegas lines] --> PY
    PY -->|projection parquet| API[FastAPI<br/>/api/v1/in-season/]
```

**1. dbt-duckdb transforms the data (SQL).** From raw nflverse parquet it builds:

- Trailing team pass and run metrics from both sides of the ball: pressure
  rate, sack rate, EPA per dropback, stuff rate, yards per carry, EPA per carry.
  Each row uses only games strictly before its week.
- `mart_ol_grade` and `mart_dl_grade`: 0-100 grades, computed as percentile ranks
  across the league within each (season, week).
- `mart_matchup_grade`: each offense's line grade minus the opponent's front
  grade, for pass and rush. A difference above 10 is Favorable and below -10 is
  Tough. For an upcoming week it uses each team's latest played grade.
- `mart_player_week_features`: one row per player-week with the stat line,
  opportunity shares, and Vegas-implied team total.
- Five singular tests, including no-future-leak and monotonic-ordering checks.

**2. Python predicts (`src/services/`).** `ProjectionService` builds each
player's expected stat line, and `lineup_optimizer.py` picks the lineup.

1. **Baseline.** Average of the player's last 3 games per stat component,
   falling back to last season if there are none. Touchdown rates are shrunk
   toward the position's league-wide rate, with weight `n / (n + 6)`, because a
   3-game touchdown count is mostly noise.
2. **Opponent defense factors.** For the pass and rush channels, a ridge
   regression fits `log(yards) = mu + offense_team + defense_team` on all team
   games before the target week. Ridge shrinks every team effect toward league
   average, which is the right prior early in a season. The prior season counts
   at weight 0.3, and `exp(defense_effect)` is clamped to 0.75-1.25.
3. **Vegas multiplier.** `1 + 0.25 * clamp((implied_total - trailing_total) / 3, -1, 1)`,
   so the multiplier stays between 0.75 and 1.25. Implied totals come from
   current Odds API lines when available and fall back to nflverse schedule
   lines.
4. **Score.** Each stat is multiplied by the matching factor, then
   dot-multiplied with the league's scoring settings. Projections are always a
   9-component stat line first and points second, so any scoring format works.
5. **Lineup.** Starters are chosen by maximum-weight bipartite matching
   (`scipy.optimize.linear_sum_assignment`). It is solved exactly, not greedily,
   so a flex-eligible player isn't wasted when a named slot needs him.

K and DEF are not modeled. They show as unprojected and are left out of the
lineup total.

**3. FastAPI serves it.** In production the container has no dbt or DuckDB, so
`src/data_sources/projections_store.py` reads marts and projections from S3 when
`MART_S3_BUCKET` is set and from local `data/` otherwise. A missing file returns
an empty result instead of raising, so endpoints degrade to a clear message.

### Refresh schedule

A GitHub Actions workflow (`.github/workflows/refresh-in-season.yml`) rebuilds
the data on Tuesday after Monday Night Football, Thursday before Thursday Night
Football, and Sunday morning. It ingests nflverse data, runs `dbt build`,
fetches Vegas lines, generates projections for PPR, half-PPR, and standard, and
uploads them to S3 with projections last. Outside the regular season it exits
without publishing. It authenticates through GitHub OIDC, never overwrites good
data on failure, and never runs two refreshes at once.

An Airflow DAG for the same chain (`airflow/dags/in_season_pipeline.py`) also
exists, with a bye-week gate that skips weeks with no games.

## How the model was evaluated

`research/` is an offline harness that backtests start/sit models by simulating
500 random rosters per season and measuring the actual points of the lineup each
model would have started, as a share of the hindsight-optimal lineup.

Results are modest, and the write-ups say so:

- On the 2025 season, the production model (v2: defense factors and Vegas)
  captured 85.4% of the hindsight-optimal lineup. A naive trailing 3-week average
  captured 85.5%. The difference is not statistically significant.
- An ablation study (`research/results/ablation.md`) tuned on 2023, validated on
  2024, and ran 2025 once, with significance from a bootstrap that resamples
  weeks. Its pre-registered rule kept v2. A robustness check using rosters
  weighted by prior-season totals favored the simpler v1 variants, so the choice
  between them is unresolved.
- The opponent-defense factor has a real but weak signal. It correlates 0.06 to
  0.08 with how far players beat their baseline.
- A snap-share baseline experiment (`research/results/snap_experiment.md`) did
  not clear the bar for adoption.

Every model reads only data from before the target week. Tests enforce this.

Run an experiment with `python -m research.run_backtest` or
`python -m research.run_ablation`.

## Draft data pipeline

ADP is the number the whole draft helper leans on, and DraftSharks publishes it
as HTML rather than an API. An Airflow DAG (`airflow/dags/adp_scrape_dag.py`)
handles ingestion on a daily schedule, running on ECS Fargate from an Astronomer
runtime image.

The DAG fans out into one task group per ranking key, covering 13 keys: redraft
in PPR, half-PPR, and standard, plus dynasty, keeper, and auction variants. Each
group runs the same four steps:

1. **Scrape** the ranking page with headless Chromium.
2. **Validate** before anything is written. A scrape is rejected if it returns
   fewer than 100 players, if any ADP falls outside 1.0 to 500.0, or if more
   than 20% of players are missing an ADP. A silently truncated scrape is worse
   than no scrape, because the API would serve it as real data.
3. **Cross-reference** the scraped names against the Sleeper player universe.
   The two sources share no common identifier, so the join is on normalized name
   plus position.
4. **Write** the validated result to S3 at
   `adp/draftsharks/{ranking_key}/latest.json`, in a version-enabled bucket.

Failures alert to Slack. The API reads these snapshots at request time and falls
back to ADP derived from Sleeper projections if one is missing, returning
`adp_source_available=false` so the client can say so rather than quietly showing
different numbers.

**Current status:** snapshots were refreshed through the preseason drafting
window, and the scheduler service is now parked at `desired_count=0`. Nobody
drafts once the season starts, and an idle Fargate task still costs money.
Snapshots can be refreshed independently of the scheduler with
`scripts/upload_draftsharks_adp_snapshot.py`, which scrapes and writes the same
snapshot format the DAG produces.

Reviving it for next preseason means flipping that count and fixing a known bug
noted in `infra/terraform/variables.tf`: the DAG re-pauses on every restart,
because the SQLite metadata database on EFS does not persist that state and
Airflow pauses new DAGs at creation by default.

## Tech stack

- **Backend:** Python 3.10, FastAPI, Pydantic, uvicorn
- **Frontend:** React 19, Vite, Tailwind CSS, React Router 7
- **Data and modeling:** dbt-duckdb, DuckDB, polars, numpy, scipy, nflreadpy
- **Pipelines:** GitHub Actions (in-season refresh), Apache Airflow 2 on the
  Astronomer runtime (ADP scrape), Selenium, BeautifulSoup
- **Infrastructure:** Terraform, Docker, GitHub Actions
- **AWS:** ECS Fargate, ALB, S3, CloudFront, DynamoDB, SES, Route 53, ECR, EFS
- **Testing:** pytest, Hypothesis (property-based tests)

## Quick start

```bash
# Backend
pip install -r requirements.txt
python scripts/sync_player_data.py   # Fetch the Sleeper player universe
python scripts/run_api.py            # API server on :8000

# Frontend (from frontend/)
npm install
npm run dev                          # Dev server on :3000, proxies to :8000
```

Interactive API docs are at `http://localhost:8000/docs` once the server is up.

### In-season data, locally

```bash
# Fetch data, build marts, pull Vegas lines, generate projections, then print
# start/sit for a Sleeper user. Needs ODDS_API_KEY in .env for live lines;
# without it the schedule lines are used.
python scripts/recommend.py --username YOUR_SLEEPER_NAME --load-current
```

Or run the stages yourself:

```bash
python scripts/ingest_nflverse.py 2025 2026
(cd dbt && dbt deps --profiles-dir . && dbt build --profiles-dir . --target dev)
python scripts/refresh_odds.py
python scripts/generate_projections.py 2026 11 --scoring ppr
```

Setting `MART_S3_BUCKET` switches the API and the projection store from local
`data/` to S3. See [In-Season Deployment](docs/DEPLOYMENT_IN_SEASON.md).

### Docker

```bash
python scripts/sync_player_data.py   # Populate data/ first
docker build -t lineuplines-api:latest .
docker run -p 8000:8000 lineuplines-api:latest
```

## Tests

```bash
pytest tests/ -v
pytest tests/ --cov=src
```

391 tests pass (1 skipped) across 42 test files. They cover the draft and in-season
endpoints, the projection service, the lineup solver, the waiver service, the
projection store, the research harness, and the ADP source registry with its S3
fallback. Hypothesis property tests in `tests/property_tests/` check
invariants such as "the optimal lineup is never worse than a greedy fill" and
"every drop/add recommendation is a strict upgrade". Sleeper is mocked at
`src.api.main.sleeper_client.<method>`, so no test depends on a live third-party
API. A further 6 DAG-integrity tests run against the Airflow project in its own
workflow.

## Deployment

Three path-filtered GitHub Actions workflows cover the backend, frontend, and
Airflow project. Each runs its tests on pull requests and deploys on merge to
`main`: the backend builds and pushes to ECR
then updates the ECS service, the frontend syncs to S3 and invalidates
CloudFront, and the Airflow image is rebuilt and its service recreated.

A fourth, scheduled workflow publishes the in-season data (see above). All of
them authenticate to AWS through GitHub OIDC, so there are no long-lived
access keys stored as repository secrets. Infrastructure lives in
`infra/terraform/` across nine modules with remote state in S3, and is applied
manually rather than from CI.

## Repo layout

```text
src/            FastAPI app, Sleeper and DraftSharks clients, ADP and VOR services,
                in-season services (projection, lineup, waiver, matchup grade)
dbt/            dbt-duckdb models and tests for the in-season marts
frontend/       React SPA (draft board, roster, lineup page)
airflow/        ADP scrape DAG, in-season DAG, source plugins, Astronomer project
infra/          Terraform modules for the AWS stack
scripts/        Data ingest, odds refresh, projection generation, S3 publish,
                local recommend client, snapshot upload
research/       Offline backtest and ablation harness for the projection model
tests/          pytest suite, including Hypothesis property tests
docs/           Extended documentation
```

## Documentation

- [API Reference](docs/API.md) — endpoints and example responses
- [Architecture](docs/ARCHITECTURE.md) — design decisions, including the in-season layers
- [In-Season Deployment](docs/DEPLOYMENT_IN_SEASON.md) — env vars, S3 layout, pipeline operation
- [AWS Deployment](docs/AWS_DEPLOYMENT.md) — the production setup and why
- [Testing](docs/TESTING.md) — mocking strategy and test organization
- [Frontend Tech Stack](docs/FRONTEND_TECH_STACK.md) — components and hooks
- [Ablation results](research/results/ablation.md) and [backtest](research/results/backtest.md)
