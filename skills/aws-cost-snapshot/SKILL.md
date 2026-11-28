---
name: aws-cost-snapshot
description: Produce a high-level AWS spend snapshot through the AWS MCP server - month-to-date, previous month, pacing, top services with month-over-month change, 60-day daily trend, 30-day forecast, credits/refunds, and linked-account breakdown. Use when the user asks "what's my AWS bill", "how much are we spending", "where's the money going", wants an executive-summary view, or as the opening step of a full audit. About 7 Cost Explorer calls (~$0.07), including spend by region and by billing entity (AWS vs Marketplace).
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-cost-snapshot

The cheapest answer to "where is the money going?". Run the scripts below
with the `aws-mcp` "run AWS script" tool (boto3). Read-only. Cost Explorer
is a global service: always use `region_name="us-east-1"`.

## When to invoke

- "What's my AWS bill?", "how much are we spending?", "is spend going up?"
- First stage of `aws-cost-audit`.
- After an architecture change, to see whether the bill moved.

Not for: one service's breakdown (`aws-cost-deep-dive`), idle resources
(`aws-waste-hunter`), spikes (`aws-cost-anomalies`).

## Cost

7 CE calls = **$0.07** (more with many linked accounts' pages). State this
before running if invoked on its own.

## Shared helper (paste at the top of each script run)

```python
import boto3, datetime as dt, json
ce = boto3.client("ce", region_name="us-east-1")

def usage(**kw):
    rows, tok = [], None
    while True:
        r = ce.get_cost_and_usage(**kw, **({"NextPageToken": tok} if tok else {}))
        rows += r["ResultsByTime"]
        tok = r.get("NextPageToken")
        if not tok:
            return rows

today = dt.date.today()
first = today.replace(day=1)
prev_first = (first - dt.timedelta(days=1)).replace(day=1)
```

Cost Explorer's `End` is exclusive and today's data is incomplete. If
`today == first` (1st of the month) there is no month-to-date yet: report
only the previous month.

## Calls

**1. Identity** (free): `boto3.client("sts").get_caller_identity()`. Print
Account and Arn. Required before anything else.

**2. Previous month + MTD by service** (1 CE call):

```python
rows = usage(TimePeriod={"Start": str(prev_first), "End": str(today)},
             Granularity="MONTHLY", Metrics=["UnblendedCost"],
             GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
# rows[0] = previous month (complete), rows[1] = current month so far
```

Per service: `prev`, `mtd`. Compute:
- `days_elapsed = (today - first).days`, `days_in_prev = (first - prev_first).days`
- **Pacing %** = `(mtd_total / days_elapsed * days_in_month) / prev_total - 1`
- **MoM delta per service** compares `mtd` projected to full month against
  `prev`; flag any service with `> 20%` change and `> $50` absolute.
- Top 10 services by `mtd` (or by `prev` if early in the month), and share
  of total. The top 3 usually hold >60% of spend.

**3. Daily series, last 60 days** (1 CE call):

```python
rows = usage(TimePeriod={"Start": str(today - dt.timedelta(days=60)), "End": str(today)},
             Granularity="DAILY", Metrics=["UnblendedCost"])
```

Look for step changes (new deployment, a cron looping, a retention policy
that stopped working) and weekly seasonality.

**4. Forecast** (1 CE call):

```python
f = ce.get_cost_forecast(TimePeriod={"Start": str(today), "End": str(today + dt.timedelta(days=30))},
                         Metric="UNBLENDED_COST", Granularity="MONTHLY",
                         PredictionIntervalLevel=80)
# f["Total"]["Amount"], f["ForecastResultsByTime"][i]["PredictionIntervalLowerBound"/"UpperBound"]
```

If it raises `DataUnavailableException` (account too new), say so.

**5. Linked accounts** (1 CE call, skip on a single non-organization
account):

```python
rows = usage(TimePeriod={"Start": str(first), "End": str(today)},
             Granularity="MONTHLY", Metrics=["UnblendedCost"],
             GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}])
```

**6. By region** (1 CE call): shows spend in regions the team may not use
(for example a stray region, or us-west-2 charges that belong to Global
Accelerator):

```python
rows = usage(TimePeriod={"Start": str(first), "End": str(today)},
             Granularity="MONTHLY", Metrics=["UnblendedCost"],
             GroupBy=[{"Type": "DIMENSION", "Key": "REGION"}])
```

**7. By billing entity** (1 CE call): separates AWS from AWS Marketplace
(third-party subscriptions such as managed WAF rule groups or AMIs):

```python
rows = usage(TimePeriod={"Start": str(first), "End": str(today)},
             Granularity="MONTHLY", Metrics=["UnblendedCost"],
             GroupBy=[{"Type": "DIMENSION", "Key": "BILLING_ENTITY"}])
```

Flag any region that is not a known primary region and costs more than
$10, and any Marketplace spend. Route both to `aws-billed-vs-existing`.

**Optional, +1 call: credits and refunds** (explains "why is my bill lower
than usage"):

```python
rows = usage(TimePeriod={"Start": str(first), "End": str(today)},
             Granularity="MONTHLY", Metrics=["UnblendedCost"],
             GroupBy=[{"Type": "DIMENSION", "Key": "RECORD_TYPE"}])
```

## What to report

- MTD, previous month, pacing %, projected month-end, forecast with its 80%
  interval.
- Top 10 services table with MoM, plus a note on the top 3.
- Daily trend with any step change called out by date.
- Linked-account table if applicable; credits/refunds if material.
- Region table (with a call-out for unexpected regions) and the AWS vs
  Marketplace split.
- Cite each call (name, dimension, date range) next to its numbers.

## Routing after the snapshot

- Top service dominates -> `aws-cost-deep-dive`.
- `EC2 - Other` or `Data Transfer` in the top 5 -> `aws-data-transfer-profiler`.
- Service up >20% MoM -> `aws-cost-anomalies` then `aws-cost-deep-dive`.
- Forecast above what the user expects -> `aws-waste-hunter`, `aws-cost-optimizer`.
- Odd region or Marketplace spend -> `aws-billed-vs-existing`.
- S3 in the top 5 -> `aws-s3-audit`.

## Gotchas

- `UnblendedCost` includes credits and refunds. For net-of-credits use
  `NetUnblendedCost`; say which one you used.
- `Amazon Elastic Compute Cloud - Compute` (instance-hours) and
  `EC2 - Other` (EBS, snapshots, NAT, data transfer) are different lines.
  Do not merge them.
- Amounts are strings in the API response: convert with `float()`.
