# aws-cost-auditor (Claude Code plugin)

A read-only AWS FinOps audit that runs through the **AWS MCP server** and
produces **one complete, self-contained HTML report**: spend insights, deep
dives, waste, rightsizing and commitment recommendations, data-transfer
analysis, tagging hygiene and cost anomalies.

Originally a bash + aws-cli skill pack by [Ar9av](https://github.com/Ar9av/aws-cost-auditor)
(MIT). This version replaces the scripts with MCP-driven skills.

## What you get

| Skill | Covers | CE cost |
|---|---|---:|
| `aws-auth-setup` | MCP connection, account/identity, permission probe, IAM policy | ~$0.01 |
| `aws-cost-snapshot` | MTD, previous month, pacing, top services, 60-day trend, forecast, accounts | ~$0.05 |
| `aws-cost-deep-dive` | One service by usage type, region, AZ, operation, account, resource | ~$0.03-0.07 each |
| `aws-waste-hunter` | Idle/orphaned EBS, EIPs, NAT, ELBs, stopped EC2, snapshots, logs, RDS, ECR (all regions) | free |
| `aws-cost-optimizer` | Cost Optimization Hub, Compute Optimizer, Trusted Advisor, Savings Plans / RI | ~$0.06 |
| `aws-data-transfer-profiler` | NAT, cross-AZ, inter-region, egress, endpoints, IPv4, by service | ~$0.02-0.03 |
| `aws-tagging-audit` | Cost-allocation tag status, spend coverage per key, untagged resources | ~$0.04 |
| `aws-cost-anomalies` | Monitors, anomalies, subscriptions | ~$0.03 |
| `aws-cost-audit` | Orchestrates all of the above, writes the HTML report | ~$0.15-0.30 total |

Run everything with `/cost-audit`, or ask in plain language ("audit my AWS
costs", "why is EC2 so expensive", "what can we delete").

## Setup

1. **Prerequisites:** [`uv`](https://docs.astral.sh/uv/) (provides `uvx`) and an AWS profile with read-only
   access (see `skills/aws-auth-setup/references/iam-policy.json`).
2. **MCP server:** `.mcp.json` registers `aws-mcp` through
   `mcp-proxy-for-aws-cli` using the profile in `AWS_AUDIT_PROFILE`
   (default `Procify-org-Reader`). Change the profile to audit another
   account:
   ```bash
   export AWS_AUDIT_PROFILE=my-other-profile
   aws sso login --profile my-other-profile   # if it is an SSO profile
   ```
3. **Start Claude Code in this folder**, approve the `aws-mcp` server when
   asked, then run `/cost-audit`.

For another project or user-wide use, install the plugin (it bundles the
skills, command, hook and `.mcp.json`) or copy `.mcp.json` into the
project.

## Output

`reports/YYYY-MM-DD-aws-cost-audit.html`: executive summary, ranked
savings table, a section per area, gaps and caveats, and an appendix with
every API call and the raw data. `reports/` is gitignored because it
contains account IDs and spend.

## Safety

Read-only is enforced in layers:

1. A read-only IAM profile (the real boundary).
2. `hooks/guard-readonly.py`, a PreToolUse hook that blocks any mutating
   boto3 call, `aws` CLI write verb, or dynamic construct (`getattr`,
   `exec`, `eval`, `subprocess`) that could hide one.
3. Optionally `--read-only` on the MCP proxy (add it to `.mcp.json` args).
4. Skill rules: cite the call behind every number; no invented dollar
   amounts (list price, excluding discounts, labelled as such); confirm
   before large Cost Explorer fan-outs.

## Layout

```
.claude-plugin/plugin.json   plugin manifest
.mcp.json                    aws-mcp server (profile via AWS_AUDIT_PROFILE)
commands/cost-audit.md       /cost-audit entry point
hooks/                       read-only guard (hooks.json + guard-readonly.py)
skills/                      one folder per skill (+ references/)
reports/                     audit output (gitignored)
```

## Licence

MIT. See [LICENSE](LICENSE). Original work copyright its author.
