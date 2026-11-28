---
name: aws-s3-audit
description: Audit S3 cost drivers through the AWS MCP server - per-bucket size and storage class, missing lifecycle rules, log buckets without expiration, versioned buckets that never expire old versions, abandoned multipart uploads, and storage growth over 30 days. Use when S3 is a top service, the account has many buckets (especially log, backup, CUR and per-environment attachment buckets), or the user asks "why is S3 expensive" / "which buckets should have lifecycle rules". Free read calls; negligible CloudWatch API cost.
license: MIT
metadata:
  author: Ar9av
  version: "2.1.0"
---

# aws-s3-audit

S3 cost is storage x class + requests + transfer. Cost Explorer
(`aws-cost-deep-dive` on `Amazon Simple Storage Service`) tells you *what
kind* of S3 cost it is; this skill tells you **which buckets** and **what
to change**. Read-only, via the `aws-mcp` "run AWS script" tool (boto3).

## When to invoke

- S3 is in the top services, or the user has many buckets.
- Log buckets (ALB, WAF, VPC flow, CloudTrail, S3 access logs), backup,
  CUR/billing and per-environment attachment buckets exist.
- "Why is S3 expensive?", "which buckets need lifecycle rules?".

Run `aws-cost-deep-dive` on S3 first when the user wants the cost split
(storage vs requests vs transfer); run this skill to find the buckets.

## Cost

S3 and CloudWatch read calls are free for practical purposes (CloudWatch
`GetMetricStatistics` is $0.01 per 1,000 requests: a few cents at most for
dozens of buckets). **0 Cost Explorer calls.**

## Script

Bucket size comes from the daily CloudWatch `AWS/S3` storage metrics, which
are published in the bucket's own region. Prices are us-east-1 list prices
per GB-month and are labelled as such; other regions differ.

```python
import boto3, datetime as dt
from botocore.exceptions import ClientError
from concurrent.futures import ThreadPoolExecutor

NOW = dt.datetime.now(dt.timezone.utc)
PRICE = {"StandardStorage": .023, "IntelligentTieringFAStorage": .023,
         "IntelligentTieringIAStorage": .0125, "StandardIAStorage": .0125,
         "OneZoneIAStorage": .01, "GlacierInstantRetrievalStorage": .004,
         "GlacierStorage": .0036, "DeepArchiveStorage": .00099,
         "ReducedRedundancyStorage": .024}
LOG_HINTS = ("log", "trail", "flow", "waf", "alb", "access", "audit", "inspector", "config")
s3 = boto3.client("s3", region_name="us-east-1")

def region_of(name):
    loc = s3.get_bucket_location(Bucket=name).get("LocationConstraint")
    return {None: "us-east-1", "": "us-east-1", "EU": "eu-west-1"}.get(loc, loc)

def audit(b):
    name = b["Name"]; row = {"bucket": name, "created": str(b["CreationDate"])[:10], "notes": []}
    try:
        reg = row["region"] = region_of(name)
        c = boto3.client("s3", region_name=reg); cw = boto3.client("cloudwatch", region_name=reg)
        # lifecycle
        try:
            rules = c.get_bucket_lifecycle_configuration(Bucket=name)["Rules"]
        except ClientError as e:
            if e.response["Error"]["Code"] != "NoSuchLifecycleConfiguration": raise
            rules = []
        active = [r for r in rules if r.get("Status") == "Enabled"]
        row["lifecycle_rules"] = len(active)
        row["has_expiration"] = any("Expiration" in r for r in active)
        row["has_noncurrent_expiry"] = any("NoncurrentVersionExpiration" in r for r in active)
        row["has_abort_mpu"] = any("AbortIncompleteMultipartUpload" in r for r in active)
        row["has_transition"] = any(r.get("Transitions") or r.get("NoncurrentVersionTransitions") for r in active)
        # versioning
        row["versioning"] = c.get_bucket_versioning(Bucket=name).get("Status", "Off")
        # size per storage class (CloudWatch, daily)
        gb, per = 0.0, {}
        for m in cw.list_metrics(Namespace="AWS/S3", MetricName="BucketSizeBytes",
                                 Dimensions=[{"Name": "BucketName", "Value": name}])["Metrics"]:
            st = next(d["Value"] for d in m["Dimensions"] if d["Name"] == "StorageType")
            pts = cw.get_metric_statistics(Namespace="AWS/S3", MetricName="BucketSizeBytes",
                    Dimensions=m["Dimensions"], StartTime=NOW - dt.timedelta(days=32), EndTime=NOW,
                    Period=86400, Statistics=["Average"])["Datapoints"]
            pts.sort(key=lambda p: p["Timestamp"])
            if pts:
                per[st] = {"gb": pts[-1]["Average"] / 1e9, "gb_30d_ago": pts[0]["Average"] / 1e9}
        row["classes"] = {k: round(v["gb"], 2) for k, v in per.items()}
        row["total_gb"] = round(sum(v["gb"] for v in per.values()), 2)
        row["growth_gb_30d"] = round(sum(v["gb"] - v["gb_30d_ago"] for v in per.values()), 2)
        row["est_monthly_usd"] = round(sum(v["gb"] * PRICE[k] for k, v in per.items() if k in PRICE), 2)
        # abandoned multipart uploads (> 7 days)
        ups = c.list_multipart_uploads(Bucket=name, MaxUploads=1000).get("Uploads", [])
        row["stale_multipart_uploads"] = sum(1 for u in ups if (NOW - u["Initiated"]).days > 7)
        # findings
        std = per.get("StandardStorage", {}).get("gb", 0)
        if not rules and std > 1:
            row["notes"].append("no lifecycle rules; up to $%.2f/mo if all Standard data were infrequently accessed (Standard to Standard-IA list-price difference, upper bound)" % (std * (.023 - .0125)))
        if any(h in name.lower() for h in LOG_HINTS) and not row["has_expiration"] and row["total_gb"] > 1:
            row["notes"].append("looks like a log/audit bucket with no expiration rule (growth %+.1f GB in 30d)" % row["growth_gb_30d"])
        if row["versioning"] == "Enabled" and not row["has_noncurrent_expiry"]:
            row["notes"].append("versioning on, no noncurrent-version expiration: old versions accumulate forever")
        if row["stale_multipart_uploads"] and not row["has_abort_mpu"]:
            row["notes"].append("%d multipart uploads older than 7 days, no abort rule (size not estimated)" % row["stale_multipart_uploads"])
    except Exception as e:
        row["error"] = str(e)[:200]
    return row

buckets = s3.list_buckets()["Buckets"]
with ThreadPoolExecutor(8) as ex:
    rows = list(ex.map(audit, buckets))
rows.sort(key=lambda r: -(r.get("est_monthly_usd") or 0))
```

Print a compact table (bucket, region, GB, list-price $/month, growth 30d,
notes) for the top 20 by cost plus every row that has notes; keep the full
list for the report's collapsible table.

## What to report

- Total stored GB and list-price storage cost; split by storage class.
- Buckets without lifecycle rules, ranked by size; log buckets without
  expiration; versioned buckets without noncurrent expiry; stale multipart
  uploads.
- Fastest growers over 30 days (these explain a rising S3 bill).
- Buckets that errored (permission, region) so gaps are explicit.
- Per-environment attachment buckets (dev / qa / prd / demo ...): compare
  sizes; a non-prod bucket larger than prod is worth a question.
- The calls made (`s3.get_bucket_lifecycle_configuration`,
  `cloudwatch.get_metric_statistics AWS/S3 BucketSizeBytes`, ...).

## Interpreting

- **Potential savings are upper bounds.** Standard to Standard-IA only helps
  data that is rarely read (IA has retrieval fees and a 30-day minimum);
  say so and never present the upper bound as a firm saving.
- **Log buckets**: expire (or transition) after the retention the team
  actually needs, commonly 30-90 days for ALB/WAF/VPC flow logs. Compliance
  trails (CloudTrail, Config) may need longer: ask.
- **CUR / billing bucket**: keep, but old report versions can be expired.
- **Requests and transfer** are not visible here; use
  `aws-cost-deep-dive` (usage type `*-Requests-Tier*`, `DataTransfer-*`) and
  `aws-data-transfer-profiler`.
- Do not recommend deleting data. This skill is detection only; lifecycle
  changes are a separate conversation with write access.
