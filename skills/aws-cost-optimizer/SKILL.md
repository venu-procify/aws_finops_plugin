---
name: aws-cost-optimizer
description: Pull cost-saving recommendations from AWS's own optimization services through the AWS MCP server - Cost Optimization Hub (aggregator), Compute Optimizer (EC2/EBS/Lambda/RDS/ECS/ASG rightsizing), Trusted Advisor cost checks (Business Support+), and Savings Plan / Reserved Instance utilization, coverage and purchase recommendations. Use when the user asks "what should I change", "how do I save money", "rightsizing", "Savings Plans", "reserved instances", "what does AWS recommend". Degrades gracefully when a service is not enrolled.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-cost-optimizer

Gets AWS's own opinion on what to change. Read-only, via the `aws-mcp`
"run AWS script" tool (boto3). Sources, best first:

1. **Cost Optimization Hub (COH)**: the aggregator. Deduplicates and ranks
   recommendations (rightsizing, idle, Savings Plans, RIs) with one savings
   estimate each. Must be enrolled once per account (Billing console ->
   Cost Optimization Hub -> Preferences). API is free.
2. **Compute Optimizer**: rightsizing for EC2, EBS, Lambda, ECS-on-Fargate,
   Auto Scaling groups, RDS. Needs opt-in and >= 14 days of metrics. Free.
3. **Trusted Advisor**: cost checks. Full API needs Business Support or
   higher. Free to call once you have the plan.
4. **Savings Plan / RI utilization, coverage, purchase recommendations**:
   Cost Explorer APIs, **$0.01 per call**.

## When to invoke

- "What should I change / rightsize / commit / buy?"
- Savings Plans, RI coverage or utilization questions.
- After a snapshot or deep dive shows expensive EC2, RDS, Lambda, EBS.
- The recommendations stage of a full audit.

Not for orphaned resources (`aws-waste-hunter` crawls every region and gives
exact IDs) or spend patterns (`aws-cost-deep-dive`).

## Cost

COH, Compute Optimizer, Trusted Advisor: free. Cost Explorer parts: about 6
calls = **$0.06** (SP utilization, SP coverage, RI utilization, RI coverage,
and 2 purchase recommendations).

## Scripts

### 1. Cost Optimization Hub

```python
import boto3
coh = boto3.client("cost-optimization-hub", region_name="us-east-1")
st = coh.list_enrollment_statuses()          # items[].status == "Active" when enrolled
enrolled = any(i["status"] == "Active" for i in st.get("items", []))
if enrolled:
    summ = coh.list_recommendation_summaries(groupBy="ResourceType")
    # summ["estimatedTotalDedupedSavings"], summ["items"][].{group, estimatedMonthlySavings, recommendationCount}
    recs, tok = [], None
    while True:
        r = coh.list_recommendations(maxResults=100, **({"nextToken": tok} if tok else {}))
        recs += r["items"]; tok = r.get("nextToken")
        if not tok: break
    # each: recommendationId, accountId, region, resourceId, currentResourceType,
    # recommendedResourceType, actionType, estimatedMonthlySavings, estimatedSavingsPercentage,
    # estimatedMonthlyCost, implementationEffort, restartNeeded, rollbackPossible, source
```

If `AccessDeniedException`: record "COH not enrolled / permission missing"
as a gap with the fix (enroll in the Billing console; needs
`cost-optimization-hub:*` read actions). Sort by `estimatedMonthlySavings`.

### 2. Compute Optimizer

```python
co = boto3.client("compute-optimizer", region_name="us-east-1")
es = co.get_enrollment_status()              # status: Active | Inactive | Pending
if es["status"] == "Active":
    summ = co.get_recommendation_summaries()  # per resource type finding counts
    ec2 = co.get_ec2_instance_recommendations(maxResults=100)["instanceRecommendations"]
    # finding (Overprovisioned/Underprovisioned/Optimized), utilizationMetrics,
    # recommendationOptions[].{instanceType, savingsOpportunity.estimatedMonthlySavings.value}
    ebs = co.get_ebs_volume_recommendations(maxResults=100)["volumeRecommendations"]
    lam = co.get_lambda_function_recommendations(maxResults=100)["lambdaFunctionRecommendations"]
```

Compute Optimizer is regional but its API aggregates the opted-in
regions; if the account is an organization member, enrolment is at the
management account. Page through `nextToken` when the list is long. Use COH
for dollar figures (deduplicated) and Compute Optimizer for the *why*
(utilization, finding). If the account has Overprovisioned findings that COH
does not list, include them as "not priced".

### 3. Trusted Advisor (cost checks)

```python
sup = boto3.client("support", region_name="us-east-1")
try:
    checks = [c for c in sup.describe_trusted_advisor_checks(language="en")["checks"]
              if c["category"] == "cost_optimizing"]
    for c in checks:
        res = sup.describe_trusted_advisor_check_result(checkId=c["id"], language="en")["result"]
        # res["status"], res["resourcesSummary"], res["categorySpecificSummary"]["costOptimizing"]["estimatedMonthlySavings"]
except Exception as e:
    ta_gap = str(e)      # SubscriptionRequiredException -> needs Business Support or higher
```

### 4. Savings Plans and Reserved Instances (Cost Explorer, $0.01 each)

```python
import datetime as dt
ce = boto3.client("ce", region_name="us-east-1")
today = dt.date.today(); start = today - dt.timedelta(days=30)
tp = {"Start": str(start), "End": str(today)}
sp_util = ce.get_savings_plans_utilization(TimePeriod=tp, Granularity="MONTHLY")
sp_cov  = ce.get_savings_plans_coverage(TimePeriod=tp, Granularity="MONTHLY")
ri_util = ce.get_reservation_utilization(TimePeriod=tp, Granularity="MONTHLY")
ri_cov  = ce.get_reservation_coverage(TimePeriod=tp, Granularity="MONTHLY")
# no commitments -> DataUnavailableException or empty totals: report "none purchased"
sp_rec = ce.get_savings_plans_purchase_recommendation(SavingsPlansType="COMPUTE_SP",
    TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT", LookbackPeriodInDays="THIRTY_DAYS")
# SavingsPlansPurchaseRecommendation.SavingsPlansPurchaseRecommendationSummary
#   .EstimatedMonthlySavingsAmount, .HourlyCommitmentToPurchase, .EstimatedSavingsPercentage
ri_rec = ce.get_reservation_purchase_recommendation(Service="Amazon Elastic Compute Cloud - Compute",
    TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT", LookbackPeriodInDays="THIRTY_DAYS")
```

## What to report

- Source status table (enrolled / not enrolled / not available) with the
  exact fix for each gap. Enrolling in COH takes one click and roughly
  doubles the recommendation pool.
- One ranked list of opportunities across sources: action type, resource,
  current monthly cost, estimated monthly savings, effort, restart needed.
  Dedupe by resource ID (COH wins over Compute Optimizer / Trusted Advisor
  for the same resource).
- Commitments: utilization %, coverage %, and purchase recommendations with
  hourly commitment and estimated savings. Utilization < 90% is a yellow
  flag; < 80% means paying on-demand plus an unused commitment. See
  `references/sp-vs-ri.md` for Savings Plan vs RI guidance.
- Total estimated monthly savings (deduped).

## Interpreting

1. Rank by savings, not by source.
2. Do not chase a $2/month saving that needs a restart; note the long tail.
3. Batch restart-required rightsizings into one maintenance window.
4. Commitment purchases are a business decision: present the numbers and
   the lookback assumptions, do not recommend a purchase unprompted when
   utilization of the existing commitment is below 90%.

## Graceful degradation

| State | Behaviour |
|---|---|
| COH not enrolled | Skip COH; use Compute Optimizer + Trusted Advisor; log the gap |
| Compute Optimizer inactive | Log the gap and how to opt in; skip |
| Trusted Advisor `SubscriptionRequiredException` | Skip; note Business Support+ is needed |
| No SPs / RIs purchased | Report zero commitments; still show purchase recommendations |
