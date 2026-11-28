---
name: aws-cost-deep-dive
description: Drill into the spend of one AWS service or dimension through the AWS MCP server - by usage type, region, availability zone, operation, linked account, and (last 14 days) resource ID. Use after a snapshot when the user asks "why is EC2 so expensive", "what's in EC2-Other", "where is the RDS money going", or to explain the top 1-3 services of an audit. About $0.03-0.07 per service.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-cost-deep-dive

Answers "why is this service so expensive?" along every Cost Explorer axis.
Read-only; run with the `aws-mcp` "run AWS script" tool. CE region is
always `us-east-1`.

## When to invoke

- The user names a service and asks what is in it.
- Follow-up to `aws-cost-snapshot` for each of the top 1-3 services.
- The user wants resource-level attribution.

Not for: NAT / cross-AZ / egress (`aws-data-transfer-profiler` knows the
EC2-Other tricks), untagged spend (`aws-tagging-audit`).

## Cost

| Part | CE calls | Cost |
|---|---|---|
| Usage type + region + operation, 30 days | 3 | $0.03 |
| `by AZ` | +1 | +$0.01 |
| `by linked account` | +1 | +$0.01 |
| Resource level (last 14 days, DAILY) | +1 | ~$0.01-0.03 |

Ask the user before resource-level or more than 3 services (ground rule 3
in `aws-cost-audit`: confirm above ~10 CE calls). Resource-level data must be enabled in Cost
Explorer preferences, covers only the last 14 days, and is limited to a
set of services; if the call raises, report it as a gap.

## Script

Service names are the exact `SERVICE` dimension values from the snapshot
(e.g. `Amazon Elastic Compute Cloud - Compute`, `EC2 - Other`,
`Amazon Relational Database Service`). Never guess; take them from the
snapshot output.

```python
import boto3, datetime as dt
ce = boto3.client("ce", region_name="us-east-1")
today = dt.date.today(); start = today - dt.timedelta(days=30)
SERVICE = "Amazon Elastic Compute Cloud - Compute"   # from the snapshot
flt = {"Dimensions": {"Key": "SERVICE", "Values": [SERVICE]}}

def by(dim, **extra):
    rows, tok, tot = [], None, {}
    while True:
        r = ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(today)},
            Granularity="MONTHLY", Metrics=["UnblendedCost"], Filter=flt,
            GroupBy=[{"Type": "DIMENSION", "Key": dim}],
            **({"NextPageToken": tok} if tok else {}))
        for t in r["ResultsByTime"]:
            for g in t["Groups"]:
                k = g["Keys"][0]; tot[k] = tot.get(k, 0) + float(g["Metrics"]["UnblendedCost"]["Amount"])
        tok = r.get("NextPageToken")
        if not tok: break
    return sorted(tot.items(), key=lambda x: -x[1])

result = {d: by(d) for d in ["USAGE_TYPE", "REGION", "OPERATION"]}
# optional: "AZ", "LINKED_ACCOUNT"
```

Resource level (last 14 days, only after the user agrees):

```python
r = ce.get_cost_and_usage_with_resources(
    TimePeriod={"Start": str(today - dt.timedelta(days=14)), "End": str(today)},
    Granularity="DAILY", Metrics=["UnblendedCost"], Filter=flt,
    GroupBy=[{"Type": "DIMENSION", "Key": "RESOURCE_ID"}])
# sum per resource across days, keep the top 20
```

## What to report per service

- Total, and the top usage types with % of the service (the top 3 usually
  carry 70-80%).
- Region split (multi-region = DR or accidental sprawl: ask whether it is
  expected), AZ split if requested, operations (matters for API-priced
  services such as S3 and DynamoDB), top resources if fetched.
- One interpretation paragraph using `references/service-playbooks.md`
  (what each usage type means and what to do), and the next skill to run.
- The calls made, with filter and date range.

## Interpreting

1. Focus on the top 3 usage types.
2. Things that should not exist: old instance families (`BoxUsage:t2.*`,
   `m4`) -> rightsizing via `aws-cost-optimizer`.
3. Unexpected regions -> flag for cleanup.
4. `*-Regional-Bytes` / AZ-clustered usage -> `aws-data-transfer-profiler`.
5. `EC2 - Other`: it is EBS (`EBS:VolumeUsage*`), snapshots
   (`EBS:SnapshotUsage`), NAT, transfer and idle EIPs; route accordingly.

## Reference

`references/service-playbooks.md`: per-service usage-type glossary and
common wins for EC2, EC2-Other, S3, RDS, Lambda, CloudWatch, DynamoDB.
