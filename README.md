<div align="center">

# AWS FinOps Plugin

**One command. Your whole AWS bill, explained, audited and written up as a single HTML report.**

A read-only [Claude Code](https://claude.com/claude-code) plugin that drives the **AWS MCP server** to pull cost insights, deep dives, waste, rightsizing and commitment recommendations, data-transfer and tagging analysis, then hands you one self-contained report.

![License](https://img.shields.io/badge/license-MIT-blue)
![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-8A63D2)
![AWS MCP](https://img.shields.io/badge/AWS-MCP%20server-FF9900)
![Access](https://img.shields.io/badge/access-read--only-2EA043)

[Quick start](#quick-start) · [What it audits](#what-it-audits) · [The report](#the-report) · [Safety](#safety-model) · [Cost](#what-it-costs-to-run) · [Layout](#repository-layout)

</div>

---

## Why this exists

AWS bills are easy to read and hard to explain. This plugin does the analyst's two-hour pass for you:

- **Where is the money going?** Spend, trend, forecast, regions, Marketplace.
- **What is wasted?** Idle and orphaned resources across every enabled region.
- **What should we change?** AWS's own recommendations, deduplicated and ranked by saving.
- **What are we billed for that doesn't exist?** Zombie spend, reconciled against live resources.
- **Who owns it?** Tag coverage and spend per environment.

Every number in the report cites the API call behind it, and nothing in your account is ever changed.

## Quick start

**Prerequisites:** [Claude Code](https://claude.com/claude-code), [`uv`](https://docs.astral.sh/uv/) (provides `uvx`), and an AWS profile with read-only access.

```bash
# 1. Point the plugin at the account you want to audit
export AWS_AUDIT_PROFILE=<your-profile>          # default: Procify-org-Reader
aws sso login --profile <your-profile>           # if it is an SSO profile

# 2. Start Claude Code in this folder, approve the "aws-mcp" server when asked
claude

# 3. Run the audit
/cost-audit
```

Or just ask in plain language: *"audit my AWS costs"*, *"why is S3 so expensive?"*, *"what can we delete?"*, *"what are we billed for that we no longer have?"*

> **Different account?** Change `AWS_AUDIT_PROFILE` and restart. The plugin never hard-codes an account ID; the audited account is whatever the profile resolves to, and it is printed at the top of every report.

## What it audits

```mermaid
flowchart LR
    A[1 Identity<br/>& permissions] --> B[2 Spend snapshot]
    B --> C[3 Billed vs existing]
    C --> D[4 Deep dives]
    D --> E[5 Waste hunter]
    E --> F[6 S3 audit]
    F --> G[7 AWS recommendations<br/>& commitments]
    G --> H[8 Data transfer]
    H --> I[9 Tagging &<br/>landscapes]
    I --> J[10 Anomalies]
    J --> K[(HTML report)]
```

| Skill | What it covers | Cost Explorer |
|---|---|---:|
| `aws-auth-setup` | MCP connection, account and identity, permission probe, minimum IAM policy | ~$0.01 |
| `aws-cost-snapshot` | Month to date, previous month, pacing, top services, 60-day trend, forecast, accounts, regions, AWS vs Marketplace | ~$0.07 |
| `aws-billed-vs-existing` | Services and regions still billing with nothing behind them; Marketplace subscriptions | ~$0.01-0.02 |
| `aws-cost-deep-dive` | One service by usage type, region, AZ, operation, account and resource, with playbooks for Config, GuardDuty, WAF, Backup, EFS and more | ~$0.03-0.07 each |
| `aws-waste-hunter` | EBS, Elastic IPs, NAT, load balancers, stopped EC2, snapshots, AMIs, log retention, RDS and Aurora clusters, VPN, VPC endpoints, alarms, EFS, Backup, KMS, WAF, Global Accelerator, across all regions | free |
| `aws-s3-audit` | Per-bucket size, lifecycle gaps, log buckets, versioning, abandoned multipart uploads, 30-day growth | free |
| `aws-cost-optimizer` | Cost Optimization Hub, Compute Optimizer, Trusted Advisor, Savings Plans and RI utilization, coverage and purchase recommendations | ~$0.06 |
| `aws-data-transfer-profiler` | NAT, cross-AZ, inter-region, internet egress, endpoints, IPv4, Global Accelerator, by generating service | ~$0.02-0.03 |
| `aws-tagging-audit` | Cost-allocation tag status, spend coverage per key, untagged resources, spend per landscape, non-prod off-hours check | ~$0.05 |
| `aws-cost-anomalies` | Anomaly monitors, recent anomalies and root causes, alert subscriptions | ~$0.03 |
| **`aws-cost-audit`** | Runs everything above in order with cost gates and writes the report | **~$0.30-0.40** |

Each skill also works on its own.

## The report

One file, `reports/YYYY-MM-DD-aws-cost-audit.html`: self-contained, no external requests, light and dark mode, print-friendly. A JSON copy of the raw data is written next to it.

| Section | You get |
|---|---|
| **Executive summary** | Month to date, last month, forecast, total savings identified, five scannable headlines |
| **Top opportunities** | One ranked, de-duplicated savings table with effort, risk and evidence |
| **Spend** | Top services, daily trend, regions, AWS vs Marketplace, linked accounts |
| **Billed vs existing** | What is still billing with nothing found, and what has already stopped |
| **Deep dives** | Usage-type and region breakdowns with interpretation |
| **Waste and S3** | Every idle or orphaned resource with list-price monthly cost |
| **Recommendations** | AWS's own rightsizing and commitment advice, ranked |
| **Data transfer, tagging, anomalies** | Buckets by cause, coverage per tag, spend per environment |
| **Gaps and caveats** | Missing enrolments, permissions and the exact fix |
| **Appendix** | Methodology, every API call with parameters, raw data |

## Safety model

The audit **never** creates, modifies, deletes, tags, starts or stops anything. This is enforced in layers:

1. **Read-only IAM profile.** The real boundary. A ready-made policy lives in [`skills/aws-auth-setup/references/iam-policy.json`](skills/aws-auth-setup/references/iam-policy.json).
2. **Guard hook.** [`hooks/guard-readonly.py`](hooks/guard-readonly.py) runs before every `aws-mcp` and Bash call and blocks mutating boto3 calls, `aws` CLI write verbs, and constructs that could hide one (`getattr`, `exec`, `eval`, `subprocess`).
3. **Optional proxy flag.** Add `--read-only` to the `aws-mcp` args in `.mcp.json` to enforce it at the proxy too.
4. **Skill rules.** Every number cites its API call; costs are AWS list price and labelled as such; nothing is guessed; large Cost Explorer fan-outs need your confirmation first.

The report is detection only. Acting on a finding is a separate step, done by you with separate permissions.

## What it costs to run

AWS bills **$0.01 per Cost Explorer API call**. A full audit makes roughly 30-40 of them, so about **$0.30-0.40**. Everything else (resource scans, S3, CloudWatch reads, Compute Optimizer, Cost Optimization Hub) is free. The plugin tells you the estimate and asks before it starts.

## Configuration

| Setting | Where | Default |
|---|---|---|
| Audited account | `AWS_AUDIT_PROFILE` environment variable | `Procify-org-Reader` |
| Default tool region | `AWS_REGION` metadata in `.mcp.json` | `ap-south-1` |
| Read-only at the proxy | add `--read-only` to `.mcp.json` args | off |

Cost Explorer and billing APIs always run in `us-east-1`; the skills set that explicitly.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `aws-mcp` tools missing | Restart the session and approve the server when prompted |
| `ExpiredToken` / SSO errors | `aws sso login --profile <profile>` |
| Everything `AccessDenied` | Apply the IAM policy above; the AWS MCP server may also need its own permissions |
| Cost Optimization Hub / Compute Optimizer empty | Not enrolled; the report lists it as a gap with the fix |
| Trusted Advisor skipped | Needs Business Support or higher |
| Wrong account audited | Check the identity line at the top of the report; set `AWS_AUDIT_PROFILE` |

## Repository layout

```
.claude-plugin/plugin.json    plugin manifest
.mcp.json                     aws-mcp server (profile via AWS_AUDIT_PROFILE)
commands/cost-audit.md        the /cost-audit entry point
hooks/                        read-only guard (hooks.json + guard-readonly.py)
skills/                       one folder per skill, each with SKILL.md (+ references/)
  aws-cost-audit/references/report-template.html
reports/                      audit output (gitignored: contains account IDs and spend)
```

## Status

The skills are written against the AWS MCP server's run-script tool (boto3) and have been syntax-checked and run through the read-only guard. Field names in some AWS responses (Cost Optimization Hub, Compute Optimizer, Global Accelerator and EFS metrics) should be confirmed on the first live run against your account.

## Credits and licence

MIT licensed. Based on [aws-cost-auditor](https://github.com/Ar9av/aws-cost-auditor) by Ar9av, rebuilt around the AWS MCP server. See [LICENSE](LICENSE); the original copyright notice is retained.
