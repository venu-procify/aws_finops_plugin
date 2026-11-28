---
name: aws-waste-hunter
description: Scan every enabled AWS region through the AWS MCP server for orphaned, idle and over-retained resources that silently accrue cost - unattached EBS volumes, unused Elastic IPs, idle NAT Gateways, load balancers with no healthy targets, stopped EC2 with attached EBS, old orphaned EBS snapshots, CloudWatch log groups with no retention, idle RDS instances, empty ECR repositories and empty target groups. Use when the user asks "what's wasted", "what can we delete", "find idle resources", "cleanup opportunities", or as the quick-wins pass of an audit. Free Describe/List/CloudWatch calls only; no Cost Explorer charges.
license: MIT
metadata:
  author: Ar9av
  version: "2.0.0"
---

# aws-waste-hunter

Finds resources that almost certainly cost money for nothing. Detection
only; it never mutates. Uses the free `Describe*` / `List*` APIs plus
CloudWatch `GetMetricStatistics` (read) through the `aws-mcp` "run AWS
script" tool (boto3). **No Cost Explorer charges.**

## When to invoke

- "What's wasted?", "what can I delete?", "find idle resources".
- Quick-wins pass right after `aws-cost-snapshot`.
- An unexplained bill increase (new waste often explains it).

Not for: rightsizing (`aws-cost-optimizer`), spend breakdown
(`aws-cost-snapshot` / `aws-cost-deep-dive`), tagging (`aws-tagging-audit`).

## Checks

| Check | Signal | List price used (us-east-1) |
|---|---|---|
| `ebs-unattached` | volume `status=available` (skip tag `cost-audit:retain`) | gp3 $0.08, gp2 $0.10, io1/io2 $0.125 (+IOPS not priced), st1 $0.045, sc1 $0.015, standard $0.05 per GB-month |
| `eip-unused` | address without `AssociationId` | $3.60 / month ($0.005/h) |
| `nat-idle` | state available, < 1 MB through NAT in 14 days (CloudWatch) | $32.85 / month hourly (+$0.045/GB processed) |
| `elb-idle` | ALB/NLB with 0 healthy targets or no target groups; Classic ELB with 0 InService | ALB/NLB $16.43, Classic $18.25 / month hourly |
| `ec2-stopped` | `stopped` for > 30 days (parse `StateTransitionReason`); attached EBS still billed | EBS size x volume price |
| `snapshot-orphan` | owned snapshot > 180 days, source volume gone, not used by any owned AMI | $0.05 per GB-month, **upper bound** (snapshots are incremental) |
| `logs-no-retention` | log group without `retentionInDays` | $0.03 per GB-month stored |
| `rds-idle` | max `DatabaseConnections` = 0 for 14 days | instance-hours **not priced** (look up the list price for the class); storage listed |
| `ecr-empty` | repository with 0 images, > 30 days old | $0 (informational only) |
| `target-group-empty` | target group with no registered targets | $0 (informational; pairs with idle LBs) |

Every cost is "list price, excluding any discount". Non-us-east-1 regions
use the us-east-1 price as an approximation: say so in the report. If a
resource cannot be priced, write `not estimated`, never guess.

## How to run

Run each script with the MCP tool. Common preamble:

```python
import boto3, datetime as dt, re
from concurrent.futures import ThreadPoolExecutor
NOW = dt.datetime.now(dt.timezone.utc)
regions = [r["RegionName"] for r in
           boto3.client("ec2", region_name="us-east-1").describe_regions()["Regions"]]

def sweep(fn, workers=8):
    def safe(r):
        try:
            return {"region": r, "findings": fn(r), "error": None}
        except Exception as e:           # AccessDenied, opt-in region, throttling...
            return {"region": r, "findings": [], "error": str(e)[:200]}
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(safe, regions))

def tags(o):
    return {t["Key"]: t["Value"] for t in o.get("Tags", [])}
```

`describe_regions()` returns enabled regions only. Record any region that
errors in the report instead of silently skipping it.

### Script 1: EC2 family (EBS, EIP, stopped instances, snapshots)

```python
VOL = {"gp3": .08, "gp2": .10, "io1": .125, "io2": .125, "st1": .045, "sc1": .015, "standard": .05}

def scan(region):
    ec2, out = boto3.client("ec2", region_name=region), []
    vols = {}
    for p in ec2.get_paginator("describe_volumes").paginate():
        for v in p["Volumes"]:
            vols[v["VolumeId"]] = v
    for v in vols.values():
        if v["State"] == "available" and "cost-audit:retain" not in tags(v):
            out.append({"check": "ebs-unattached", "resource_id": v["VolumeId"],
                "evidence": {"gb": v["Size"], "type": v["VolumeType"], "created": str(v["CreateTime"])[:10]},
                "est_monthly_usd": round(v["Size"] * VOL.get(v["VolumeType"], .10), 2)})
    for a in ec2.describe_addresses()["Addresses"]:
        if "AssociationId" not in a:
            out.append({"check": "eip-unused", "resource_id": a.get("AllocationId") or a["PublicIp"],
                "evidence": {"ip": a["PublicIp"]}, "est_monthly_usd": 3.60})
    for p in ec2.get_paginator("describe_instances").paginate(
            Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}]):
        for r in p["Reservations"]:
            for i in r["Instances"]:
                m = re.search(r"\((\d{4}-\d{2}-\d{2})", i.get("StateTransitionReason", ""))
                if not m: continue
                days = (NOW.date() - dt.date.fromisoformat(m.group(1))).days
                if days <= 30: continue
                ebs = [vols[b["Ebs"]["VolumeId"]] for b in i.get("BlockDeviceMappings", [])
                       if "Ebs" in b and b["Ebs"]["VolumeId"] in vols]
                out.append({"check": "ec2-stopped", "resource_id": i["InstanceId"],
                    "evidence": {"stopped_days": days, "type": i["InstanceType"], "ebs_gb": sum(v["Size"] for v in ebs)},
                    "est_monthly_usd": round(sum(v["Size"] * VOL.get(v["VolumeType"], .10) for v in ebs), 2)})
    ami_snaps = {b["Ebs"]["SnapshotId"] for i in ec2.describe_images(Owners=["self"])["Images"]
                 for b in i.get("BlockDeviceMappings", []) if "Ebs" in b and "SnapshotId" in b["Ebs"]}
    for p in ec2.get_paginator("describe_snapshots").paginate(OwnerIds=["self"]):
        for s in p["Snapshots"]:
            age = (NOW - s["StartTime"]).days
            if age > 180 and s["VolumeId"] not in vols and s["SnapshotId"] not in ami_snaps:
                out.append({"check": "snapshot-orphan", "resource_id": s["SnapshotId"],
                    "evidence": {"age_days": age, "gb": s["VolumeSize"], "source_volume": s["VolumeId"]},
                    "est_monthly_usd": round(s["VolumeSize"] * .05, 2)})
    return out

ec2_results = sweep(scan)
```

### Script 2: NAT Gateways and load balancers

```python
def scan(region):
    ec2 = boto3.client("ec2", region_name=region)
    cw = boto3.client("cloudwatch", region_name=region)
    out = []
    for p in ec2.get_paginator("describe_nat_gateways").paginate(
            Filter=[{"Name": "state", "Values": ["available"]}]):
        for n in p["NatGateways"]:
            total = 0
            for metric in ("BytesOutToDestination", "BytesOutToSource"):
                r = cw.get_metric_statistics(Namespace="AWS/NATGateway", MetricName=metric,
                    Dimensions=[{"Name": "NatGatewayId", "Value": n["NatGatewayId"]}],
                    StartTime=NOW - dt.timedelta(days=14), EndTime=NOW, Period=86400, Statistics=["Sum"])
                total += sum(d["Sum"] for d in r["Datapoints"])
            if total < 1_000_000:
                out.append({"check": "nat-idle", "resource_id": n["NatGatewayId"],
                    "evidence": {"bytes_14d": int(total), "vpc": n.get("VpcId")}, "est_monthly_usd": 32.85})
    elb = boto3.client("elbv2", region_name=region)
    for p in elb.get_paginator("describe_load_balancers").paginate():
        for lb in p["LoadBalancers"]:
            tgs = elb.describe_target_groups(LoadBalancerArn=lb["LoadBalancerArn"])["TargetGroups"]
            healthy = sum(1 for tg in tgs for t in elb.describe_target_health(
                TargetGroupArn=tg["TargetGroupArn"])["TargetHealthDescriptions"]
                if t["TargetHealth"]["State"] == "healthy")
            if healthy == 0:
                out.append({"check": "elb-idle", "resource_id": lb["LoadBalancerName"],
                    "evidence": {"type": lb["Type"], "target_groups": len(tgs), "healthy": 0,
                                 "created": str(lb["CreatedTime"])[:10]}, "est_monthly_usd": 16.43})
    clb = boto3.client("elb", region_name=region)
    for lb in clb.describe_load_balancers()["LoadBalancerDescriptions"]:
        h = clb.describe_instance_health(LoadBalancerName=lb["LoadBalancerName"])["InstanceStates"]
        if not any(s["State"] == "InService" for s in h):
            out.append({"check": "elb-idle", "resource_id": lb["LoadBalancerName"],
                "evidence": {"type": "classic", "instances": len(h)}, "est_monthly_usd": 18.25})
    for p in elb.get_paginator("describe_target_groups").paginate():
        for tg in p["TargetGroups"]:
            if not tg.get("LoadBalancerArns") and not elb.describe_target_health(
                    TargetGroupArn=tg["TargetGroupArn"])["TargetHealthDescriptions"]:
                out.append({"check": "target-group-empty", "resource_id": tg["TargetGroupName"],
                    "evidence": {}, "est_monthly_usd": 0})
    return out

net_results = sweep(scan, workers=6)
```

An ALB that was just deployed can briefly show 0 healthy: check
`created` before recommending deletion.

### Script 3: CloudWatch Logs, RDS, ECR

```python
def scan(region):
    out = []
    logs = boto3.client("logs", region_name=region)
    for p in logs.get_paginator("describe_log_groups").paginate():
        for g in p["logGroups"]:
            if "retentionInDays" not in g and g.get("storedBytes", 0) > 0:
                gb = g["storedBytes"] / 1e9
                out.append({"check": "logs-no-retention", "resource_id": g["logGroupName"],
                    "evidence": {"stored_gb": round(gb, 2)}, "est_monthly_usd": round(gb * .03, 2)})
    rds, cw = boto3.client("rds", region_name=region), boto3.client("cloudwatch", region_name=region)
    for p in rds.get_paginator("describe_db_instances").paginate():
        for d in p["DBInstances"]:
            r = cw.get_metric_statistics(Namespace="AWS/RDS", MetricName="DatabaseConnections",
                Dimensions=[{"Name": "DBInstanceIdentifier", "Value": d["DBInstanceIdentifier"]}],
                StartTime=NOW - dt.timedelta(days=14), EndTime=NOW, Period=86400, Statistics=["Maximum"])
            if r["Datapoints"] and max(x["Maximum"] for x in r["Datapoints"]) == 0:
                out.append({"check": "rds-idle", "resource_id": d["DBInstanceIdentifier"],
                    "evidence": {"class": d["DBInstanceClass"], "engine": d["Engine"],
                                 "storage_gb": d.get("AllocatedStorage"), "multi_az": d.get("MultiAZ")},
                    "est_monthly_usd": None})   # not estimated: price the class separately
    ecr = boto3.client("ecr", region_name=region)
    for p in ecr.get_paginator("describe_repositories").paginate():
        for repo in p["repositories"]:
            age = (NOW - repo["createdAt"]).days
            if age > 30 and not ecr.list_images(repositoryName=repo["repositoryName"], maxResults=1)["imageIds"]:
                out.append({"check": "ecr-empty", "resource_id": repo["repositoryName"],
                    "evidence": {"age_days": age}, "est_monthly_usd": 0})
    return out

misc_results = sweep(scan, workers=6)
```

Cap the output: keep every finding's compact fields, but print only counts
and the top 30 by cost per check so the context stays small; keep the full
list for the report's collapsible resource table.

## What to report

- Per check: count, total list-price monthly cost, top resources.
- Grand total of priced waste, with unpriced items (RDS) listed separately.
- Regions that returned an error (and why).
- For each finding a one-line suggested action, marked "detection only".
- The call behind each check (e.g. `ec2.describe_volumes(status=available)`).

## Interpreting findings

- **Detached EBS > 14 days**: almost always safe to snapshot-and-delete.
- **Idle NAT**: may be a deployment artifact or a DR-only VPC; confirm.
- **Stopped EC2 > 30 days**: $0/hour but EBS keeps billing.
- **Logs with no retention**: a policy gap that grows forever, not
  necessarily waste today.
- **Idle ALB**: $16/month for nothing; double-check it is not mid-deploy or
  a Route 53 target.
- See `references/waste-signals.md` for false-positive risk per check and
  tunable thresholds (14-day windows, 30/180-day ages).

## Remediation

Detection only. This plugin cannot and must not delete or modify anything.
The user (or a separate write-capable process) acts on the list.
