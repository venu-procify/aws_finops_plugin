---
name: aws-auth-setup
description: Verify the AWS MCP connection and read-only access before an audit - confirm which account and identity the MCP profile resolves to, probe each permission the audit needs, and troubleshoot when the aws-mcp server is missing, not authenticated, or pointed at the wrong profile. Use at the start of every audit, when any aws-mcp call fails with credentials / AccessDenied / expired-token errors, when the user wants to switch profile or account, or when they need the minimum IAM policy to give their admin.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-auth-setup

First stage of every audit. It makes sure the `aws-mcp` MCP server is
connected to the **intended** account with **read-only** access, and tells
the user exactly what is missing.

## How the plugin reaches AWS

`.mcp.json` registers the `aws-mcp` server:

```json
"aws-mcp": {
  "command": "uvx",
  "args": ["mcp-proxy-for-aws-cli@latest",
           "https://aws-mcp.us-east-1.api.aws/mcp",
           "--profile", "${AWS_AUDIT_PROFILE:-Procify-org-Reader}",
           "--metadata", "AWS_REGION=ap-south-1"]
}
```

- The audited account is whatever the profile resolves to. **To audit a
  different account, set `AWS_AUDIT_PROFILE` to another profile name (or
  edit the default) and restart the session.** Never hard-code an account
  ID anywhere; always read it from `sts.get_caller_identity()`.
- `AWS_REGION=ap-south-1` is only the default region for the tool. Cost
  Explorer and billing APIs live in `us-east-1`; scripts always pass
  `region_name` explicitly.
- The proxy supports `--read-only`; add it to the args to enforce
  read-only at the proxy as well. The plugin's PreToolUse hook also blocks
  mutating calls regardless.

## Step 1: is the MCP connected?

Look for the `aws-mcp` tool (a "run AWS script" tool). If it is not
available, do not guess; tell the user:

1. Restart the Claude Code session / reload the window, and approve the
   `aws-mcp` server when prompted (project-scoped servers need approval).
2. If the profile uses SSO: `aws sso login --profile <profile>`; static keys
   or role profiles need no login. Expired tokens give `ExpiredToken` /
   `UnauthorizedSSOTokenError` / `InvalidClientTokenId`.
3. `uvx` must be installed (`uvx --version`). The server also needs its own
   IAM permission to be invoked (the AWS MCP Server uses `aws-mcp:*`
   actions); check the AWS MCP Server documentation if connection succeeds
   but every call is denied.
4. Profile name wrong or changed: set `AWS_AUDIT_PROFILE` and restart.

## Step 2: identity and permission probe

Run once and show the user the result **before any paid Cost Explorer
call**:

```python
import boto3, datetime as dt
sts = boto3.client("sts")
ident = sts.get_caller_identity()           # Account, Arn, UserId
print("Account:", ident["Account"], "Identity:", ident["Arn"])

def probe(name, fn):
    try:
        fn(); return (name, "ok")
    except Exception as e:
        return (name, type(e).__name__ + ": " + str(e)[:120])

today = dt.date.today()
checks = [
    ("ec2:DescribeRegions",        lambda: boto3.client("ec2", region_name="us-east-1").describe_regions()),
    ("cloudwatch:ListMetrics",     lambda: boto3.client("cloudwatch", region_name="us-east-1").list_metrics(Namespace="AWS/EC2")),
    ("tagging:GetTagKeys",         lambda: boto3.client("resourcegroupstaggingapi", region_name="us-east-1").get_tag_keys()),
    ("cost-optimization-hub",      lambda: boto3.client("cost-optimization-hub", region_name="us-east-1").list_enrollment_statuses()),
    ("compute-optimizer",          lambda: boto3.client("compute-optimizer", region_name="us-east-1").get_enrollment_status()),
    ("support (Trusted Advisor)",  lambda: boto3.client("support", region_name="us-east-1").describe_trusted_advisor_checks(language="en")),
    ("organizations",              lambda: boto3.client("organizations", region_name="us-east-1").describe_organization()),
    ("ce:GetCostAndUsage ($0.01)", lambda: boto3.client("ce", region_name="us-east-1").get_cost_and_usage(
        TimePeriod={"Start": str(today - dt.timedelta(days=2)), "End": str(today - dt.timedelta(days=1))},
        Granularity="DAILY", Metrics=["UnblendedCost"])),
]
for r in [probe(n, f) for n, f in checks]: print(r)
```

Interpretation:

| Probe | Failure means | Effect |
|---|---|---|
| `ce:GetCostAndUsage` | no Cost Explorer access (or CE not enabled: enable it in the Billing console, data takes ~24h) | **stop**: no spend data |
| `ec2:DescribeRegions` | no EC2 read | waste-hunter and tagging cannot sweep regions |
| `cost-optimization-hub` | not enrolled / no permission | gap, optimizer uses other sources |
| `compute-optimizer` | not opted in | gap |
| `support` | `SubscriptionRequiredException` (needs Business Support+) | Trusted Advisor skipped |
| `organizations` | not an org member / not management account | linked-account breakdown skipped |

Report the account ID, identity ARN, whether it looks like a management
account, and the list of gaps with the exact fix. If the identity has write
permissions (for example an admin role), tell the user a read-only
profile is strongly recommended; the audit will not use them either way.

## Step 3: hand off

Pass the account ID, identity and gap list to the orchestrator
(`aws-cost-audit`) so they appear in the report header and gaps section.

## Minimum IAM policy

`references/iam-policy.json` is the read-only policy to give an admin;
`references/minimal-iam-policy.md` explains each permission for a security
review. It covers Cost Explorer, Cost Optimization Hub, Compute Optimizer,
Trusted Advisor, Budgets, EC2/ELB/RDS/ECR/Logs/CloudWatch describe calls,
the Tagging API and Organizations read access.
