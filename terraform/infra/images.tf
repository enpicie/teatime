# ── Feature: hand-set event images ───────────────────────────────────────────
# /set-icon and /set-banner store an organizer's upload here; sites load it
# from the CloudFront distribution (docs/events-design.md, "Images"). The bucket
# is private: only the distribution reads it (Origin Access Control), only the
# deferred worker writes and deletes, and only under events/.
#
# Provider docs: aws_s3_bucket, aws_s3_bucket_public_access_block,
# aws_s3_bucket_ownership_controls, aws_s3_bucket_policy,
# aws_cloudfront_origin_access_control, aws_cloudfront_response_headers_policy,
# aws_cloudfront_distribution, data aws_cloudfront_cache_policy
# (https://registry.terraform.io/providers/hashicorp/aws/latest/docs).
# OAC and its bucket policy:
# https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html
#
# prevent_destroy below refuses a plan that replaces the bucket or the
# distribution, or destroys them while this file is in the configuration.
# Removing this file (re-releasing a tag older than 1.3.0) destroys them: never
# do that (docs/events-design.md, "Operations").

# S3 bucket names are global: the account id makes this one unique without a guess.
data "aws_caller_identity" "current" {}

# AWS's managed "CachingOptimized" policy: long TTLs, no cookies, headers or
# query strings in the cache key. Every stored file has a new name, so a cached
# copy never goes stale.
data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}

resource "aws_s3_bucket" "images" {
  bucket = "${var.app_name}-images-${var.deployment_env}-${data.aws_caller_identity.current.account_id}"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "images" {
  bucket = aws_s3_bucket.images.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# OAC needs ACLs off (bucket owner enforced), the default for new buckets; stated here.
resource "aws_s3_bucket_ownership_controls" "images" {
  bucket = aws_s3_bucket.images.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_cloudfront_origin_access_control" "images" {
  name                              = "${var.app_name}-images-${var.deployment_env}"
  description                       = "CloudFront reads the ${var.app_name} images bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# Any site may use the images, in an <img>, a canvas or fetch; nothing is sniffed.
resource "aws_cloudfront_response_headers_policy" "images" {
  name    = "${var.app_name}-images-${var.deployment_env}"
  comment = "CORS for any origin (GET, HEAD) and nosniff"

  cors_config {
    access_control_allow_credentials = false

    access_control_allow_headers {
      items = ["*"]
    }

    access_control_allow_methods {
      items = ["GET", "HEAD"]
    }

    access_control_allow_origins {
      items = ["*"]
    }

    origin_override = true
  }

  security_headers_config {
    content_type_options {
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "images" {
  enabled         = true
  is_ipv6_enabled = true
  comment         = "${var.app_name} hand-set event images (${var.deployment_env})"
  # The cheapest: North America and Europe edges only.
  price_class = "PriceClass_100"

  origin {
    origin_id                = "images-bucket"
    domain_name              = aws_s3_bucket.images.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.images.id
  }

  default_cache_behavior {
    target_origin_id           = "images-bucket"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.images.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The default *.cloudfront.net certificate: no custom domain.
  viewer_certificate {
    cloudfront_default_certificate = true
  }

  lifecycle {
    prevent_destroy = true
  }
}

# Only this distribution may read, and only objects.
resource "aws_s3_bucket_policy" "images" {
  bucket = aws_s3_bucket.images.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowCloudFrontReadOnly"
        Effect    = "Allow"
        Principal = { Service = "cloudfront.amazonaws.com" }
        Action    = "s3:GetObject"
        Resource  = "${aws_s3_bucket.images.arn}/*"
        Condition = {
          StringEquals = {
            "AWS:SourceArn" = aws_cloudfront_distribution.images.arn
          }
        }
      }
    ]
  })

  depends_on = [aws_s3_bucket_public_access_block.images]
}

# The deferred worker stores and deletes hand-set images, under events/ only.
# The bot and the weekly refresh get no S3 access.
resource "aws_iam_role_policy" "deferred_worker_images_policy" {
  name = "LambdaS3ImagesPolicy-${local.deferred_worker_name}-${var.deployment_env}"
  role = aws_iam_role.deferred_worker_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ImagesWriteAndDelete"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.images.arn}/events/*"
      }
    ]
  })
}
