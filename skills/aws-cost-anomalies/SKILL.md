---
name: aws-cost-anomalies
description: Surface AWS Cost Anomaly Detection findings through the AWS MCP server - configured monitors, anomalies in the last 90 days with impact and root causes, and alert subscriptions. Use when the user asks "is there a cost spike", "why did the bill jump", "anomaly alerts", "unexpected charges", or when a snapshot shows an unusual month-over-month jump. Also reports the gap when no monitors exist. About 3 Cost Explorer calls ($0.03).
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-cost-anomalies

AWS Cost Anomaly Detection is a managed ML service that flags statistically
unusual spend. The service is free; the API calls below bill as Cost
Explorer calls (about $0.03). Read-only, via the `aws-mcp` "run AWS
script" tool (boto3). If the user has unexplained bill movement, look here
before hand-rolling a deep dive.

## When to invoke

- Cost spikes, jumps, surprises, "why did the bill go up".
- A snapshot shows a service up more than 20% month over month.
- A new workload launch and the user wants reassurance.
- Part of a full audit.

## Script

```python
import boto3, datetime as dt
ce = boto3.client("ce", region_name="us-east-1")
today = dt.date.today(); start = today - dt.timedelta(days=90)
MIN_IMPACT = 100.0                       # USD; use 0 to see everything

monitors = ce.get_anomaly_monitors().get("AnomalyMonitors", [])
subs = ce.get_anomaly_subscriptions().get("AnomalySubscriptions", [])

anoms, tok = [], None
while True:
    r = ce.get_anomalies(DateInterval={"StartDate": str(start), "EndDate": str(today)},
                         TotalImpact={"NumericOperator": "GREATER_THAN_OR_EQUAL", "StartValue": MIN_IMPACT},
                         **({"NextPageToken": tok} if tok else {}))
    anoms += r.get("Anomalies", []); tok = r.get("NextPageToken")
    if not tok: break
# each anomaly: AnomalyId, AnomalyStartDate, AnomalyEndDate, MonitorArn, DimensionValue,
#   RootCauses[{Service, Region, LinkedAccount, UsageType}],
#   Impact{MaxImpact, TotalImpact, TotalActualSpend, TotalExpectedSpend, TotalImpactPercentage}
```

If `get_anomalies` rejects a 90-day window, retry in two 45-day windows.
Treat an `AccessDenied` as a permission gap and say so.

## What to report

- **Monitors**: name, type (`DIMENSIONAL` / `CUSTOM`), dimension. Zero
  monitors is a gap: recommend the default AWS-services monitor (free,
  covers the whole account). Creating it needs write permission, which this
  plugin does not have: tell the user it is a one-time console action.
- **Subscriptions**: who is alerted, threshold, frequency. No
  subscriptions means anomalies are detected but nobody is told.
- **Anomalies**: date range, root-cause service / usage type / region /
  account, total impact USD, impact % vs expected, expected vs actual.
  Sorted by total impact, with the call and window used.

## Interpreting

- Single-service root cause -> `aws-cost-deep-dive` on that service.
- Usage-type spike with a stable service total -> the usage mix shifted
  (for example Spot to on-demand): look deeper.
- Several simultaneous anomalies -> often a deployment or region failover;
  suggest correlating with CloudTrail (the user can do this separately).
- Zero anomalies with zero monitors does **not** mean no anomalies
  occurred: it means nothing was watching.
