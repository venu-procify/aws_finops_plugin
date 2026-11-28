---
name: aws-tagging-audit
description: Measure AWS cost-allocation tag hygiene through the AWS MCP server - which tag keys are activated for cost allocation, what share of spend carries each required tag, and which resources are missing required keys. Use when the user asks about "tagging", "untagged resources", "cost allocation tags", "chargeback", "showback", or needs tag-based budgets/filters to work. 1 + N Cost Explorer calls (N = required keys), about $0.04 for 3 keys.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-tagging-audit

You cannot do chargeback, showback or per-team budgets if the bill is not
tagged. This skill answers: **what share of spend is tagged (per key)?**
and **which resources are the biggest untagged offenders?**
Read-only, via the `aws-mcp` "run AWS script" tool (boto3).

## When to invoke

- "How well tagged are we?", "untagged spend", "tag compliance".
- Before setting up tag-based budgets or Cost Explorer filters.
- After a snapshot, if the user wants per-team / per-project attribution.

## Inputs

Required tag keys: ask the user; default `Project`, `Environment`, `Owner`.
Look-back: 30 days.

## Cost

1 + N Cost Explorer calls = **$0.01 x (1 + N)**, plus 1 for the
landscape view (Step 4): about $0.05 for 3 required keys. The Resource
Groups Tagging API and EventBridge reads are free.

## Scripts

### Step 1: which cost-allocation tags are active

```python
import boto3, datetime as dt
ce = boto3.client("ce", region_name="us-east-1")
tags, tok, errors = [], None, []
try:
    while True:
        r = ce.list_cost_allocation_tags(MaxResults=100, **({"NextToken": tok} if tok else {}))
        tags += r.get("CostAllocationTags", []); tok = r.get("NextToken")
        if not tok: break
except Exception as e:
    errors.append(("ce.list_cost_allocation_tags", str(e)[:300]))
active = {t["TagKey"] for t in tags if t["Status"] == "Active"}
```

If the call failed, say so; do **not** claim every key is inactive. Only
activated keys can be used for grouping and filtering in Cost Explorer,
Budgets and CUR. Activation takes 24-48 hours to apply.

### Step 2: spend coverage per required key

```python
REQUIRED = ["Project", "Environment", "Owner"]
today = dt.date.today(); start = today - dt.timedelta(days=30)
coverage = []
for key in REQUIRED:
    try:
        r = ce.get_cost_and_usage(TimePeriod={"Start": str(start), "End": str(today)},
              Granularity="MONTHLY", Metrics=["UnblendedCost"],
              GroupBy=[{"Type": "TAG", "Key": key}])
    except Exception as e:            # skip the key; never report a fake 0%
        errors.append(("ce.get_cost_and_usage TAG=" + key, str(e)[:300])); continue
    tagged = untagged = 0.0
    for t in r["ResultsByTime"]:
        for g in t["Groups"]:
            val = g["Keys"][0].split("$", 1)[-1]          # "Project$backend" -> "backend"
            amt = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if val == "": untagged += amt
            else: tagged += amt
    total = tagged + untagged
    coverage.append({"key": key, "active": key in active, "total": round(total, 2),
        "tagged": round(tagged, 2), "untagged": round(untagged, 2),
        "covered_pct": round(tagged / total * 100, 1) if total else 0})
```

### Step 3: resources missing required keys (all regions)

```python
from concurrent.futures import ThreadPoolExecutor
regions = [x["RegionName"] for x in
           boto3.client("ec2", region_name="us-east-1").describe_regions()["Regions"]]

def scan(region):
    api = boto3.client("resourcegroupstaggingapi", region_name=region)
    out = []
    try:
        for p in api.get_paginator("get_resources").paginate(ResourcesPerPage=100):
            for res in p["ResourceTagMappingList"]:
                have = {t["Key"] for t in res.get("Tags", [])}
                missing = [k for k in REQUIRED if k not in have]
                if missing:
                    arn = res["ResourceARN"]
                    out.append({"arn": arn, "service": arn.split(":")[2], "region": region, "missing": missing})
    except Exception as e:
        errors.append(("tagging get_resources " + region, str(e)[:300]))
    return out

with ThreadPoolExecutor(8) as ex:
    untagged = [x for part in ex.map(scan, regions) for x in part]
```

Summarise: total count, count by service (worst-tagged resource types),
and a sample of ~100 ARNs.

### Step 4: spend by landscape / environment (1 CE call)

Ask the user which tag key marks the environment or landscape (for example
dev, qa, prd, demo and customer landscapes). If they do not know, list
candidates from `boto3.client("resourcegroupstaggingapi", region_name="us-east-1").get_tag_keys()`
(look for `Environment`, `env`, `Landscape`, `Stage`, `Tier`) and ask. Never
assume a key.

```python
LANDSCAPE_KEY = "Environment"          # confirmed with the user
r = ce.get_cost_and_usage(TimePeriod={"Start": str(start), "End": str(today)},
      Granularity="MONTHLY", Metrics=["UnblendedCost"],
      GroupBy=[{"Type": "TAG", "Key": LANDSCAPE_KEY}, {"Type": "DIMENSION", "Key": "SERVICE"}])
# aggregate: per landscape total, top 3 services, and the untagged ("") bucket
```

Report cost per landscape, each landscape's share, and the untagged
remainder. The key must be activated for cost allocation (Step 1) or the
result is all-untagged.

### Step 5: off-hours scheduling check for non-production

Non-prod landscapes that run 24x7 are a common saving. From Step 4, take the
compute-type services (`Amazon Elastic Compute Cloud - Compute`,
`Amazon Relational Database Service`) for each non-prod landscape.

```python
ev = boto3.client("events", region_name="ap-south-1")        # use the primary region
rules, tok = [], None
while True:
    r = ev.list_rules(**({"NextToken": tok} if tok else {}))
    rules += r["Rules"]; tok = r.get("NextToken")
    if not tok: break
sched = [x for x in rules if x.get("ScheduleExpression")]
# show name, schedule, state (ENABLED / DISABLED) for rules whose name or target
# suggests start/stop scheduling, via ev.list_targets_by_rule(Rule=name)
```

If start/stop schedulers exist (for example Lambda functions named
`*start*` / `*stop*`), verify they are **ENABLED** and actually cover the
non-prod resources; if the non-prod compute cost shows no weekday/weekend or
night pattern, the scheduler is probably not effective. If none exist,
estimate the opportunity as an **upper bound**: running 10 h x 5 days is 50 of
168 weekly hours, so at most about 70% of that landscape's *compute* cost
(storage and fixed fees do not scale down). State the assumption and never
present it as a firm saving.

## What to report

- Cost per landscape table (Step 4) and the off-hours check (Step 5).
- Required keys table: active for cost allocation (yes / no), covered %,
  untagged $, tagged $.
- Inactive required keys: the single biggest fix (activate in the Billing
  console -> Cost allocation tags; needs write permission, which this
  plugin does not have).
- Worst-tagged services and a sample of untagged resources.
- Any `errors` (an incomplete result must say so).

**The untagged-resource list is a lower bound.** The Tagging API returns
only resources that are, or once were, tagged, so never-tagged resources
can be missing. The Cost Explorer `untagged` amount per key is the
authoritative measure of untagged spend. Some resource types are not
taggable at all; do not count those as violations.

## Interpreting

- Required key not active -> nothing downstream can use it.
- Low coverage on an active key -> governance gap; recommend Tag Policies
  (AWS Organizations) or tag-on-create SCPs.
- Backfilling tags on the top untagged spenders usually recovers most of
  the attribution gap.
