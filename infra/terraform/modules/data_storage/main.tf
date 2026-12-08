variable "project" { type = string }
variable "ecs_task_role_arn" { type = string }

# Name of the GitHub Actions OIDC role (compute module). The scheduled
# refresh-in-season workflow assumes it to upload marts/odds/projections.
variable "github_actions_role_name" { type = string }

# S3 bucket for player ADP data (currently baked into Docker image;
# this bucket is ready for a future migration where the container loads data from S3 at startup)
resource "aws_s3_bucket" "player_data" {
  bucket = "${var.project}-player-data-prod"
  tags   = { Name = "${var.project}-player-data" }
}

resource "aws_s3_bucket_versioning" "player_data" {
  bucket = aws_s3_bucket.player_data.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_public_access_block" "player_data" {
  bucket                  = aws_s3_bucket.player_data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Allow the ECS task role to read data files from this bucket
resource "aws_iam_role_policy" "ecs_task_s3_read" {
  name = "${var.project}-ecs-task-s3-read"

  # We can't use role_name here since we only have the ARN.
  # Extract the role name from the ARN: arn:aws:iam::<acct>:role/<name>
  role = element(split("/", var.ecs_task_role_arn), length(split("/", var.ecs_task_role_arn)) - 1)

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "ReadPlayerData"
      Effect = "Allow"
      Action = ["s3:GetObject", "s3:ListBucket"]
      Resource = [
        aws_s3_bucket.player_data.arn,
        "${aws_s3_bucket.player_data.arn}/*",
      ]
    }]
  })
}

# Allow the GitHub Actions role (scheduled refresh-in-season workflow) to
# publish the in-season data the hosted API reads. Scoped to exactly the
# prefixes scripts/publish_to_s3.py writes, so the role cannot touch the ADP
# data or anything else in the bucket through this statement.
resource "aws_iam_role_policy" "github_actions_publish_in_season" {
  name = "${var.project}-github-actions-publish-in-season"
  role = var.github_actions_role_name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "PublishInSeasonObjects"
        Effect = "Allow"
        Action = ["s3:PutObject", "s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.player_data.arn}/marts/*",
          "${aws_s3_bucket.player_data.arn}/odds/*",
          "${aws_s3_bucket.player_data.arn}/projections/*",
        ]
      },
      {
        Sid      = "ListInSeasonPrefixes"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.player_data.arn
        Condition = {
          StringLike = {
            "s3:prefix" = ["marts/*", "odds/*", "projections/*"]
          }
        }
      },
    ]
  })
}
