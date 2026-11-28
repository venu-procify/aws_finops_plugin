---
name: aws-cost-audit
description: Top-level orchestrator for a complete AWS cost audit using the AWS MCP server. Runs aws-auth-setup, aws-cost-snapshot, aws-billed-vs-existing, aws-cost-deep-dive, aws-waste-hunter, aws-s3-audit, aws-cost-optimizer, aws-data-transfer-profiler, aws-tagging-audit and aws-cost-anomalies in order, with cost gates, then writes ONE complete self-contained HTML report. Use when the user asks for "a full audit", "audit my AWS costs", "comprehensive cost review", "FinOps review", "cost insights and recommendations", or anything implying they want the whole picture rather than one question.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-cost-audit

Runs every other skill in this plugin and produces **one complete HTML
report**. All AWS access goes through the `aws-mcp` MCP server (a "run AWS
script" tool that executes boto3). There are no local scripts and no `aws`
CLI.

## Ground rules (apply to every stage)

1. **Read-only, always.** Only `get_*`, `list_*`, `describe_*`, `batch_get_*`
   style calls. Never create, modify, delete, tag, start, stop or invoke
   anything. A hook blocks mutating calls; do not try to work around it.
2. **Verify identity first.** Stage 1 must succeed before anything else. The
   audited account is whatever the MCP profile points at: never assume or
   hard-code an account ID. Print the account and identity at the top of
   the report.
3. **Cost Explorer costs $0.01 per call** (`ce:Get*`). Count calls. Tell the
   user the estimate and ask before a stage that adds more than ~10 calls
   in total or uses hourly granularity. A default audit is ~$0.30-0.40.
4. **Cite the call.** Every number in the report must carry the API call that
   produced it (e.g. `ce.get_cost_and_usage(GroupBy=SERVICE, 2026-10-01..2026-11-28)`),
   so the user can reproduce it.
5. **No invented dollar amounts.** Costs come from Cost Explorer or from AWS
   list prices, labelled "list price, excluding any discount". If a saving
   can't be priced, say "not estimated". Never guess blended rates.
6. **Degrade gracefully.** If a service isn't enrolled or the profile lacks a
   permission, record it as a *gap* with the exact fix, and continue.

## Flow

| # | Stage (skill) | CE calls | Gate |
|---|---|---|---|
| 1 | `aws-auth-setup`: identity + permission probe | 1 | stop on failure |
| 2 | `aws-cost-snapshot`: spend, trend, top services, forecast, regions, Marketplace | ~7 | none |
| 3 | `aws-billed-vs-existing`: billed services/regions with nothing behind them | 1-2 | none |
| 4 | `aws-cost-deep-dive` on the top 1-3 services | ~3 each | ask: which services, resource-level? |
| 5 | `aws-waste-hunter`: idle/orphaned resources, all regions (5 scripts) | 0 | none |
| 6 | `aws-s3-audit`: per-bucket lifecycle, growth, log buckets | 0 | none |
| 7 | `aws-cost-optimizer`: COH, Compute Optimizer, TA, SP/RI | ~6 | none |
| 8 | `aws-data-transfer-profiler` | 2-3 | none |
| 9 | `aws-tagging-audit` (incl. spend by landscape, off-hours check) | 2 + N keys | ask for required tag keys and the landscape tag key |
| 10 | `aws-cost-anomalies` | 3 | none |
| 11 | Build and write the HTML report | 0 | none |

A default audit is about **$0.30-0.40** in Cost Explorer charges. Before
stage 2, state the plan and the estimated total CE spend and ask the user to
confirm. If they asked for specific areas only, run just those stages
(always 1, plus 11).

Ask once, up front, for anything stages need from the user: required tag
keys, the landscape/environment tag key, whether the bill goes through a
reseller or partner (see "Reseller caveat"), and which regions are primary.

Keep each stage's results in a compact structure as you go (a short list of
findings with `amount`, `evidence`, `call`). You will need them for the
report; do not re-query.

## The report

Output files (create `reports/` if missing, never overwrite an existing
report: add `-2`, `-3` to the name):

- `reports/YYYY-MM-DD-aws-cost-audit.html`: the complete report, one
  self-contained file (inline CSS, no external requests, no JavaScript
  required).
- `reports/YYYY-MM-DD-aws-cost-audit.json`: the raw collected data (also
  embedded in the HTML appendix).

Start from `references/report-template.html` in this skill. Fill every
section; if a stage was skipped or failed, keep the section and say why.
Required content:

1. **Header**: account ID, identity ARN, region(s) covered, period, date run,
   total Cost Explorer calls and their cost.
2. **Executive summary** (≤ 5 bullets, scannable in 30 seconds): monthly
   spend, MoM change, forecast, total identified savings, biggest single
   opportunity.
3. **Top opportunities**: ranked table of every savings item across stages:
   action, source skill, estimated monthly savings, effort, risk, evidence
   (resource IDs + the API call).
4. **One section per stage**: spend snapshot (incl. region and Marketplace
   split), billed-vs-existing, deep dives, waste, S3, AWS recommendations +
   commitments, data transfer, tagging (incl. spend by landscape and the
   off-hours check), anomalies. Use the inline bar chart / table components
   from the template.
5. **Gaps and caveats**: not enrolled (COH, Compute Optimizer, Anomaly
   Detection), missing permissions, resource-level data off, list-price
   assumptions, "untagged list is a lower bound".
6. **Appendix**: methodology, every API call with parameters, raw data JSON.

**Reseller caveat.** If the account is billed through a reseller or managed
services partner (the user will know, or Cost Explorer shows credits /
discounts that do not match list prices), Cost Explorer amounts may be
discounted or credited, so list-price savings estimates can **overstate**
the real saving. Say so in the Gaps section and mark list-price estimates
accordingly. Do not assume either way: ask.

**Zombie spend** (from `aws-billed-vs-existing`) goes in the opportunities
table only for items billing in the latest month with nothing found;
"historical only" items are informational.

Savings in the "Top opportunities" table must not double count: Cost
Optimization Hub already dedupes its own items, and Compute Optimizer /
Trusted Advisor findings often overlap with waste-hunter findings on the
same resource ID. Count each resource once and note overlaps.

When done, tell the user the report path, the headline (≤ 5 bullets), the
gaps found, and the CE spend. Do not paste the whole report in chat.

## Remediation

The audit is detection only. Suggested actions are listed in the report;
executing them is a separate conversation with separate (write)
permissions, outside this plugin.
