---
name: aws-data-transfer-profiler
description: Decompose the opaque AWS data-transfer bill through the AWS MCP server - NAT Gateway processing, cross-AZ, inter-region, internet egress, CloudFront, VPC endpoints and public IPv4 - by usage type, region and generating service, with optional per-NAT-gateway cost. Recommends fixes (Gateway VPC Endpoints, traffic locality, CloudFront, PrivateLink). Use when "EC2 - Other" or "Data Transfer" is large, or the user asks "why is my networking bill so high". 2-3 Cost Explorer calls.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-data-transfer-profiler

Data transfer is the most expensive-per-gigabyte part of AWS and the
hardest to attribute. This skill pulls every transfer-related usage type,
buckets it by remediation strategy and attributes it to services.
Read-only, via the `aws-mcp` "run AWS script" tool (boto3). CE region is
`us-east-1`.

## When to invoke

- `EC2 - Other` is in the top 5 services, or `Data Transfer` is a line.
- Questions about NAT, egress, cross-AZ, inter-region or CloudFront cost.
- Planning a VPC redesign.

## Cost

2 CE calls = **$0.02** (usage type x region, and service x usage type).
`--nat-deep` adds 1 call ($0.01): per-NAT-gateway cost via
`get_cost_and_usage_with_resources` (last 14 days only; resource-level data
must be enabled in Cost Explorer preferences; if it is not, report the gap).

Inbound internet transfer is free in AWS, so there is no ingress bucket.
Inbound inter-region and cross-AZ bytes are billed on the sending side and
appear in the `inter_region` / `cross_az` buckets.

## Buckets

| Bucket | Usage types (regex on the usage-type string) | Typical fix |
|---|---|---|
| `nat_processing` | `NatGateway` (Bytes, Hours) | Gateway VPC Endpoints for S3/DynamoDB (free), Interface Endpoints, PrivateLink |
| `cross_az` | `Regional-Bytes` | Pin stateful services to one AZ, zonal affinity, LB cross-zone settings |
| `inter_region` | `-AWS-(In\|Out)-Bytes` (e.g. `USE1-USW2-AWS-Out-Bytes`) | Question cross-region replication / reads |
| `internet_egress` | `CloudFront`, `DataTransfer-Out-Bytes` | CloudFront, Global Accelerator, compression |
| `vpc_endpoints` | `VpcEndpoint` | Consolidate endpoints; compare with NAT cost |
| `public_ipv4` | `PublicIPv4` | IPv6, release idle EIPs (`aws-waste-hunter`) |
| `global_accelerator` | any row whose **service** is `AWS Global Accelerator` (set from the by-service pass, regardless of usage type): fixed hourly fee + data-transfer premium | Confirm every accelerator carries traffic; see `aws-waste-hunter` `ga-idle` |
| `other_transfer` | any other `Bytes` | Inspect manually |

Real usage types carry an uppercase region prefix (`USE1-NatGateway-Bytes`,
`EUC1-DataTransfer-Regional-Bytes`), so match on the suffix text, not on
lowercase region names.

## Scripts

```python
import boto3, datetime as dt, re
ce = boto3.client("ce", region_name="us-east-1")
today = dt.date.today(); start = today - dt.timedelta(days=30)
tp = {"Start": str(start), "End": str(today)}

def bucket(ut):
    if "NatGateway" in ut: return "nat_processing"
    if "Regional-Bytes" in ut: return "cross_az"
    if re.search(r"-AWS-(In|Out)-Bytes", ut): return "inter_region"
    if "CloudFront" in ut or "DataTransfer-Out-Bytes" in ut: return "internet_egress"
    if "VpcEndpoint" in ut: return "vpc_endpoints"
    if "PublicIPv4" in ut: return "public_ipv4"
    if "Bytes" in ut: return "other_transfer"
    return None

def pages(**kw):
    rows, tok = [], None
    while True:
        r = ce.get_cost_and_usage(**kw, **({"NextPageToken": tok} if tok else {}))
        rows += r["ResultsByTime"]; tok = r.get("NextPageToken")
        if not tok: return rows

# Call 1: usage type x region
rows = pages(TimePeriod=tp, Granularity="MONTHLY", Metrics=["UnblendedCost", "UsageQuantity"],
             GroupBy=[{"Type": "DIMENSION", "Key": "USAGE_TYPE"}, {"Type": "DIMENSION", "Key": "REGION"}])
# Call 2: service x usage type (who generates it)
svc = pages(TimePeriod=tp, Granularity="MONTHLY", Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "DIMENSION", "Key": "USAGE_TYPE"}])
```

In the by-service pass, override the bucket to `global_accelerator` when
the service name is `AWS Global Accelerator`. Classify each group's usage
type with `bucket()`, drop rows with amount 0
or no bucket, then total per bucket, per usage type (top 15), per region,
and per (service, bucket) (top 20).

Optional NAT deep-dive (+1 call):

```python
r = ce.get_cost_and_usage_with_resources(
    TimePeriod={"Start": str(today - dt.timedelta(days=14)), "End": str(today)},
    Granularity="MONTHLY", Metrics=["UnblendedCost"],
    Filter={"Dimensions": {"Key": "USAGE_TYPE", "MatchOptions": ["CONTAINS"], "Values": ["NatGateway"]}},
    GroupBy=[{"Type": "DIMENSION", "Key": "RESOURCE_ID"}, {"Type": "DIMENSION", "Key": "USAGE_TYPE"}])
```

## Recommendations (emit for any bucket > 10% of transfer cost)

- **nat_processing**: Gateway VPC Endpoints for S3 and DynamoDB where NAT
  bytes are high. Endpoints cost $0; NAT charges $0.045/GB processed on top
  of the hourly fee. Saving: potentially 40-80% of NAT bytes in that region;
  label it an estimate, not a measured figure.
- **cross_az**: audit LB cross-zone settings, EKS pod placement, Kafka /
  Elasticsearch / RDS replica placement. Cross-AZ is $0.01/GB each way.
- **internet_egress**: CloudFront in front of public origins (origin to
  CloudFront transfer is free and its per-GB rate is lower); check for
  unintended public reads.
- **inter_region**: is replication / cross-region reads needed? $0.02/GB.
  Often accidental (DR replication left on, dev pointing at a prod DB in
  another region).
- **public_ipv4**: since Feb 2024 every public IPv4 is $0.005/hour ($3.60 /
  month) whether idle or attached.

Prices are AWS list prices, excluding discounts and tiering. Do not state a
saving in dollars unless computed from the measured bucket amount; give
ranges as percentages of the measured bucket.

## What to report

Total transfer cost and % of the bill; the bucket table; top usage types
with top region; the "which service generates it" table; NAT per-resource
table if fetched; recommendations; the calls made.

`references/data-transfer-reference.md` has the full usage-type glossary and
the route-table change for Gateway endpoints.
