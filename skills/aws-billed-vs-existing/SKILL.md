---
name: aws-billed-vs-existing
description: Reconcile what AWS bills against what actually exists, through the AWS MCP server - find services and regions with recent charges but no matching resources (deleted ElastiCache or RDS still billing, spend in an unused region, Marketplace subscriptions, Global Accelerator side charges). Use when the user asks "why am I billed for something I don't have", "what are these small charges", "what's in us-west-2", or as the zombie-spend pass of an audit. 1 Cost Explorer call (+1 optional) plus free describe/list calls.
license: MIT
metadata:
  author: Ar9av
  version: "2.1.0"
---

# aws-billed-vs-existing

Cost Explorer shows spend by service and region; resource APIs show what is
provisioned now. The gap between them is where surprises live: a service
billed for months with nothing left, a region you forgot, a Marketplace
subscription, a side charge from another service. Read-only, via the
`aws-mcp` "run AWS script" tool (boto3).

## When to invoke

- "Why am I billed for X when I deleted it?"
- Many tiny line items or a region the team does not use.
- Marketplace charges (for example managed WAF rule groups, AMI
  subscriptions).
- Zombie-spend pass of a full audit.

## Cost

1 CE call = **$0.01** (service x region, last 90 days). +1 call ($0.01) for
Marketplace / billing-entity detail if needed. Resource probes are free.

## Step 1: billed, by service and region (90 days)

```python
import boto3, datetime as dt
ce = boto3.client("ce", region_name="us-east-1")
today = dt.date.today(); first = today.replace(day=1)
start = (first - dt.timedelta(days=90)).replace(day=1)       # 3 full months + MTD
rows, tok = [], None
while True:
    r = ce.get_cost_and_usage(TimePeriod={"Start": str(start), "End": str(today)},
        Granularity="MONTHLY", Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "DIMENSION", "Key": "REGION"}],
        **({"NextPageToken": tok} if tok else {}))
    rows += r["ResultsByTime"]; tok = r.get("NextPageToken")
    if not tok: break
billed = {}                                   # (service, region) -> {month: amount}
for t in rows:
    m = t["TimePeriod"]["Start"][:7]
    for g in t["Groups"]:
        a = float(g["Metrics"]["UnblendedCost"]["Amount"])
        if a > 0:
            billed.setdefault(tuple(g["Keys"]), {})[m] = a
```

Keep rows with 90-day total >= $0.50 (ignore dust, but list the count and
total of dust rows). Note: Tax, Support and credits are billing lines, not
services: classify them separately.

## Step 2: what exists (probe per billed service/region)

Only probe pairs that are billed. Run each probe in the billed region;
`global` services (IAM, Route 53, CloudFront, Support) are skipped.

```python
def exists(service, region):
    """Return (count, detail) or (None, 'no probe')."""
    S = lambda n: boto3.client(n, region_name=region)
    if "ElastiCache" in service:
        c = S("elasticache"); n = len(c.describe_cache_clusters()["CacheClusters"]) + len(c.describe_replication_groups()["ReplicationGroups"])
        return n, "clusters + replication groups"
    if "Relational Database" in service:
        c = S("rds"); n = len(c.describe_db_instances()["DBInstances"]) + len(c.describe_db_clusters()["DBClusters"])
        return n, "instances + clusters"
    if "Elastic Compute Cloud" in service or service == "EC2 - Other":
        c = S("ec2"); i = sum(len(r["Instances"]) for r in c.describe_instances()["Reservations"])
        v = len(c.describe_volumes()["Volumes"]); n_ = len(c.describe_nat_gateways()["NatGateways"]); e = len(c.describe_addresses()["Addresses"])
        s = len(c.describe_snapshots(OwnerIds=["self"])["Snapshots"])
        return i + v + n_ + e + s, "instances %d, volumes %d, NAT %d, EIP %d, snapshots %d" % (i, v, n_, e, s)
    if "Elastic Load Balancing" in service:
        return len(S("elbv2").describe_load_balancers()["LoadBalancers"]) + len(S("elb").describe_load_balancers()["LoadBalancerDescriptions"]), "load balancers"
    if "OpenSearch" in service or "Elasticsearch" in service:
        return len(S("opensearch").list_domain_names()["DomainNames"]), "domains"
    if "Redshift" in service:
        return len(S("redshift").describe_clusters()["Clusters"]), "clusters"
    if "DynamoDB" in service:
        return len(S("dynamodb").list_tables()["TableNames"]), "tables"
    if "Kubernetes" in service:
        return len(S("eks").list_clusters()["clusters"]), "EKS clusters"
    if "Managed Streaming for Apache Kafka" in service:
        return len(S("kafka").list_clusters_v2()["ClusterInfoList"]), "MSK clusters"
    if "FSx" in service:
        return len(S("fsx").describe_file_systems()["FileSystems"]), "file systems"
    if "Elastic File System" in service:
        return len(S("efs").describe_file_systems()["FileSystems"]), "file systems"
    if "Backup" in service:
        return len(S("backup").list_backup_vaults()["BackupVaultList"]), "vaults"
    if "Global Accelerator" in service:
        return len(boto3.client("globalaccelerator", region_name="us-west-2").list_accelerators()["Accelerators"]), "accelerators (control plane is us-west-2)"
    if "WAF" in service:
        w = S("wafv2"); n = len(w.list_web_acls(Scope="REGIONAL").get("WebACLs", []))
        if region == "us-east-1":
            n += len(w.list_web_acls(Scope="CLOUDFRONT").get("WebACLs", []))
        return n, "web ACLs (regional" + (" + CloudFront" if region == "us-east-1" else "") + ")"
    if "Lambda" in service:
        return len(S("lambda").list_functions()["Functions"]), "functions"
    if "Simple Queue" in service:
        return len(S("sqs").list_queues().get("QueueUrls", [])), "queues"
    if "CloudWatch" in service:
        return len(S("cloudwatch").describe_alarms()["MetricAlarms"]), "alarms (logs/metrics not counted)"
    return None, "no probe"

result = []
for (svc, reg), months in sorted(billed.items(), key=lambda kv: -sum(kv[1].values())):
    if reg in ("global", "NoRegion") or sum(months.values()) < 0.5: continue
    try: n, d = exists(svc, reg)
    except Exception as e: n, d = None, "probe error: " + str(e)[:80]
    result.append({"service": svc, "region": reg, "months": months, "total_90d": round(sum(months.values()), 2), "found": n, "detail": d})
```

Services with `no probe` are still reported (billed, existence unknown):
mark them "verify manually" and point to `aws-cost-deep-dive`.

## Step 3: classify

| Verdict | Rule | Meaning / action |
|---|---|---|
| **Billing, nothing exists** | `found == 0` and the **latest** month (including MTD) is > 0 | Real zombie spend: a leftover subscription, a resource in another account/region, a Marketplace item, or stored data not shown by the probe. Investigate first. |
| **Historical only** | `found == 0` and the latest month is 0 / absent | Already cleaned up; note the 90-day amount and that it has stopped. (Example: a cluster deleted last month.) |
| **Region with spend, no resources** | whole region billed, every probed service `found == 0` | Check for cross-region side charges (for example Global Accelerator creates VPC / IPv4 charges in us-west-2) before calling it a leak. |
| **Active** | `found > 0` | Normal; covered by the other skills. |
| **Unverified** | no probe | Billed, existence unknown. |

Say clearly that "found == 0" only means the probe saw none in that
account and region: a resource can still live in a member account if this
profile only sees one.

## Marketplace and billing entity (optional, +1 CE call)

```python
r = ce.get_cost_and_usage(TimePeriod={"Start": str(first), "End": str(today)},
    Granularity="MONTHLY", Metrics=["UnblendedCost"],
    GroupBy=[{"Type": "DIMENSION", "Key": "BILLING_ENTITY"}, {"Type": "DIMENSION", "Key": "SERVICE"}])
```

Rows under `AWS Marketplace` are third-party subscriptions (managed WAF
rule groups, AMI subscriptions, SaaS). Marketplace subscriptions cannot be
listed through this API: tell the user to review **AWS Marketplace ->
Manage subscriptions** in the console and cancel what is unused.

## What to report

- Table: service, region, 90-day total, last full month, this month,
  resources found (with detail), verdict.
- Total of "billing, nothing exists" (recurring) vs "historical only".
- Marketplace subscriptions and their monthly cost.
- Regions with spend and what is (not) in them.
- Dust: count and total of items under $0.50.
- The calls made.
