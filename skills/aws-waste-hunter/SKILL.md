---
name: aws-waste-hunter
description: Scan every enabled AWS region through the AWS MCP server for orphaned, idle and over-retained resources that silently accrue cost - unattached EBS volumes, unused Elastic IPs, idle NAT Gateways, load balancers with no healthy targets, stopped EC2 with attached EBS, old orphaned EBS snapshots, CloudWatch log groups with no retention, idle RDS instances, empty ECR repositories, empty target groups, idle Aurora/RDS clusters and old manual snapshots, unused AMIs, down VPN tunnels, duplicate VPC interface endpoints, stale CloudWatch alarms, idle EFS file systems, AWS Backup recovery points with no expiry, disabled KMS keys, unattached WAF web ACLs and idle Global Accelerators. Use when the user asks "what's wasted", "what can we delete", "find idle resources", "cleanup opportunities", or as the quick-wins pass of an audit. Free Describe/List/CloudWatch calls only; no Cost Explorer charges.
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
| `rds-cluster-idle` | Aurora/RDS cluster with 0 connections for 14 days; Serverless v2 shows min/max ACU | $0.12 per ACU-hour x min ACU x members (floor; 0 min ACU can pause) |
| `rds-snapshot-old` | manual snapshot > 90 days | RDS $0.095 per GB-month (upper bound); Aurora cluster snapshots not estimated |
| `ami-unused` | owned AMI > 90 days, not used by any instance or launch template in the region | backing snapshot GB x $0.05 (upper bound) |
| `vpn-down` | Site-to-Site VPN with every tunnel DOWN | $36.50 / month per connection |
| `vpc-endpoint-duplicate` | several interface endpoints for the same service in one VPC | $7.30 / month per endpoint per AZ |
| `alarm-insufficient-data` | alarm in INSUFFICIENT_DATA > 30 days (also a broken-monitoring signal) | $0.10 / month standard alarm |
| `cw-dashboards` | dashboards beyond the 3 free | $3 / month each |
| `efs-idle` / `efs-no-lifecycle` | 0 client connections for 14 days; no move-to-IA policy | Standard $0.30, IA $0.025 per GB-month |
| `backup-no-expiry` | recovery point > 180 days with no delete date | EBS / EFS backups $0.05 per GB-month; others not estimated |
| `kms-disabled` | customer-managed key in `Disabled` state | $1 / month |
| `waf-unattached` | regional or CloudFront web ACL attached to no resource | $5 + $1 per rule / month (managed/Marketplace rule groups and requests extra) |
| `ga-idle` | accelerator with no endpoints, or no traffic in 14 days | ~$18.25 / month fixed (+ data-transfer premium) |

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

### Script 4: databases, AMIs, network, monitoring, storage services

Uses the same preamble (`NOW`, `regions`, `sweep`, `tags`).

```python
def scan(region):
    out = []
    ec2, rds = boto3.client("ec2", region_name=region), boto3.client("rds", region_name=region)
    cw = boto3.client("cloudwatch", region_name=region)
    ago14 = NOW - dt.timedelta(days=14)

    def max14(ns, metric, dim, val):          # None = no datapoints
        pts = cw.get_metric_statistics(Namespace=ns, MetricName=metric,
            Dimensions=[{"Name": dim, "Value": val}], StartTime=ago14, EndTime=NOW,
            Period=86400, Statistics=["Maximum"])["Datapoints"]
        return max((p["Maximum"] for p in pts), default=None)

    # RDS / Aurora clusters idle for 14 days
    for p in rds.get_paginator("describe_db_clusters").paginate():
        for c in p["DBClusters"]:
            if max14("AWS/RDS", "DatabaseConnections", "DBClusterIdentifier", c["DBClusterIdentifier"]) == 0:
                sv2 = c.get("ServerlessV2ScalingConfiguration")
                floor = sv2["MinCapacity"] * .12 * 730 * len(c["DBClusterMembers"]) if sv2 else None
                out.append({"check": "rds-cluster-idle", "resource_id": c["DBClusterIdentifier"],
                    "evidence": {"engine": c["Engine"], "members": len(c["DBClusterMembers"]),
                                 "acu_min": sv2 and sv2["MinCapacity"], "acu_max": sv2 and sv2["MaxCapacity"]},
                    "est_monthly_usd": round(floor, 2) if floor else None})   # min ACU 0 can pause: not priced
    # old manual snapshots (RDS and Aurora)
    cut = NOW - dt.timedelta(days=90)
    for p in rds.get_paginator("describe_db_snapshots").paginate(SnapshotType="manual"):
        for s in p["DBSnapshots"]:
            if s["SnapshotCreateTime"] < cut:
                out.append({"check": "rds-snapshot-old", "resource_id": s["DBSnapshotIdentifier"],
                    "evidence": {"age_days": (NOW - s["SnapshotCreateTime"]).days, "gb": s["AllocatedStorage"]},
                    "est_monthly_usd": round(s["AllocatedStorage"] * .095, 2)})
    for p in rds.get_paginator("describe_db_cluster_snapshots").paginate(SnapshotType="manual"):
        for s in p["DBClusterSnapshots"]:
            if s["SnapshotCreateTime"] < cut:
                out.append({"check": "rds-snapshot-old", "resource_id": s["DBClusterSnapshotIdentifier"],
                    "evidence": {"age_days": (NOW - s["SnapshotCreateTime"]).days, "aurora": True},
                    "est_monthly_usd": None})                                 # Aurora size not estimated

    # AMIs older than 90 days not used by any instance or launch template here
    used = set()
    for p in ec2.get_paginator("describe_instances").paginate():
        used |= {i["ImageId"] for r in p["Reservations"] for i in r["Instances"]}
    for p in ec2.get_paginator("describe_launch_templates").paginate():
        for lt in p["LaunchTemplates"]:
            for v in ec2.describe_launch_template_versions(LaunchTemplateId=lt["LaunchTemplateId"])["LaunchTemplateVersions"]:
                used.add(v["LaunchTemplateData"].get("ImageId"))
    for im in ec2.describe_images(Owners=["self"])["Images"]:
        created = dt.datetime.fromisoformat(im["CreationDate"].replace("Z", "+00:00"))
        if im["ImageId"] not in used and (NOW - created).days > 90:
            gb = sum(b["Ebs"].get("VolumeSize", 0) for b in im.get("BlockDeviceMappings", []) if "Ebs" in b)
            out.append({"check": "ami-unused", "resource_id": im["ImageId"],
                "evidence": {"name": im.get("Name"), "age_days": (NOW - created).days, "snapshot_gb": gb,
                             "note": "verify no ASG / other account uses it"},
                "est_monthly_usd": round(gb * .05, 2)})

    # VPN connections with every tunnel DOWN; duplicate interface endpoints
    for v in ec2.describe_vpn_connections()["VpnConnections"]:
        t = v.get("VgwTelemetry", [])
        if v["State"] == "available" and t and all(x["Status"] == "DOWN" for x in t):
            out.append({"check": "vpn-down", "resource_id": v["VpnConnectionId"],
                "evidence": {"tunnels": len(t), "note": "may be down only because the on-prem side is idle"},
                "est_monthly_usd": 36.50})
    seen = {}
    for p in ec2.get_paginator("describe_vpc_endpoints").paginate():
        for e in p["VpcEndpoints"]:
            if e["VpcEndpointType"] == "Interface":
                seen.setdefault((e["VpcId"], e["ServiceName"]), []).append(e)
    for (vpc, svc), eps in seen.items():
        for e in eps[1:]:
            azs = max(1, len(e.get("SubnetIds", [])))
            out.append({"check": "vpc-endpoint-duplicate", "resource_id": e["VpcEndpointId"],
                "evidence": {"service": svc, "vpc": vpc, "azs": azs}, "est_monthly_usd": round(7.30 * azs, 2)})

    # CloudWatch: alarms in INSUFFICIENT_DATA > 30 days, dashboards beyond the 3 free
    old = NOW - dt.timedelta(days=30)
    for p in cw.get_paginator("describe_alarms").paginate(StateValue="INSUFFICIENT_DATA", AlarmTypes=["MetricAlarm"]):
        for a in p["MetricAlarms"]:
            if a["StateUpdatedTimestamp"] < old:
                out.append({"check": "alarm-insufficient-data", "resource_id": a["AlarmName"],
                    "evidence": {"namespace": a.get("Namespace"), "metric": a.get("MetricName"),
                                 "since": str(a["StateUpdatedTimestamp"])[:10]}, "est_monthly_usd": .10})
    dash = cw.list_dashboards().get("DashboardEntries", [])
    if len(dash) > 3:
        out.append({"check": "cw-dashboards", "resource_id": "%d dashboards" % len(dash),
            "evidence": {"free": 3}, "est_monthly_usd": 3.0 * (len(dash) - 3)})

    # EFS: idle file systems and file systems without a move-to-IA policy
    efs = boto3.client("efs", region_name=region)
    for p in efs.get_paginator("describe_file_systems").paginate():
        for fs in p["FileSystems"]:
            sz, fid = fs["SizeInBytes"], fs["FileSystemId"]
            std, ia = sz.get("ValueInStandard", sz["Value"]) / 1e9, sz.get("ValueInIA", 0) / 1e9
            conns = max14("AWS/EFS", "ClientConnections", "FileSystemId", fid)
            policy = efs.describe_lifecycle_configuration(FileSystemId=fid)["LifecyclePolicies"]
            if conns in (0, None):
                out.append({"check": "efs-idle", "resource_id": fid, "evidence": {"name": fs.get("Name"), "gb": round(std + ia, 1),
                    "connections_14d": conns}, "est_monthly_usd": round(std * .30 + ia * .025, 2)})
            elif not policy and std > 1:
                out.append({"check": "efs-no-lifecycle", "resource_id": fid, "evidence": {"name": fs.get("Name"), "standard_gb": round(std, 1),
                    "note": "upper bound, only if data is rarely read"}, "est_monthly_usd": round(std * (.30 - .025), 2)})

    # AWS Backup: recovery points > 180 days with no scheduled deletion, aggregated per vault/type
    bk, agg = boto3.client("backup", region_name=region), {}
    for pv in bk.get_paginator("list_backup_vaults").paginate():
        for vault in pv["BackupVaultList"]:
            for pr in bk.get_paginator("list_recovery_points_by_backup_vault").paginate(BackupVaultName=vault["BackupVaultName"]):
                for rp in pr["RecoveryPoints"]:
                    if (NOW - rp["CreationDate"]).days > 180 and not rp.get("CalculatedLifecycle", {}).get("DeleteAt"):
                        a = agg.setdefault((vault["BackupVaultName"], rp.get("ResourceType")), {"n": 0, "gb": 0.0})
                        a["n"] += 1; a["gb"] += rp.get("BackupSizeInBytes", 0) / 1e9
    for (vname, rtype), a in agg.items():
        out.append({"check": "backup-no-expiry", "resource_id": "%s / %s" % (vname, rtype),
            "evidence": {"recovery_points": a["n"], "gb": round(a["gb"], 1)},
            "est_monthly_usd": round(a["gb"] * .05, 2) if rtype in ("EBS", "EFS") else None})

    # KMS: disabled customer-managed keys still cost $1/month
    kms = boto3.client("kms", region_name=region)
    for p in kms.get_paginator("list_keys").paginate():
        for k in p["Keys"]:
            d = kms.describe_key(KeyId=k["KeyId"])["KeyMetadata"]
            if d["KeyManager"] == "CUSTOMER" and d["KeyState"] == "Disabled":
                out.append({"check": "kms-disabled", "resource_id": d["KeyId"],
                    "evidence": {"description": d.get("Description", "")[:60]}, "est_monthly_usd": 1.0})

    # WAF (regional): web ACLs attached to nothing
    waf, marker = boto3.client("wafv2", region_name=region), None
    kinds = ["APPLICATION_LOAD_BALANCER", "API_GATEWAY", "APPSYNC", "COGNITO_USER_POOL",
             "APP_RUNNER_SERVICE", "VERIFIED_ACCESS_INSTANCE"]
    while True:
        r = waf.list_web_acls(Scope="REGIONAL", Limit=100, **({"NextMarker": marker} if marker else {}))
        for acl in r["WebACLs"]:
            attached, errs = 0, 0
            for kind in kinds:
                try: attached += len(waf.list_resources_for_web_acl(WebACLArn=acl["ARN"], ResourceType=kind)["ResourceArns"])
                except Exception: errs += 1
            if attached == 0:
                rules = len(waf.get_web_acl(Name=acl["Name"], Scope="REGIONAL", Id=acl["Id"])["WebACL"]["Rules"])
                out.append({"check": "waf-unattached", "resource_id": acl["Name"],
                    "evidence": {"rules": rules, "partial_check": errs > 0,
                                 "note": "managed/Marketplace rule groups and request fees are extra"},
                    "est_monthly_usd": 5.0 + rules})
        marker = r.get("NextMarker")
        if not marker: break
    return out

misc2_results = sweep(scan, workers=6)
```

### Script 5: global / special-region services

Global Accelerator's control plane and metrics live in `us-west-2`;
CloudFront-scope WAF in `us-east-1`. Run once, not per region.

```python
out = []
waf, cf = boto3.client("wafv2", region_name="us-east-1"), boto3.client("cloudfront", region_name="us-east-1")
for acl in waf.list_web_acls(Scope="CLOUDFRONT", Limit=100)["WebACLs"]:
    items = cf.list_distributions_by_web_acl_id(WebACLId=acl["ARN"]).get("DistributionList", {}).get("Items") or []
    if not items:
        out.append({"check": "waf-unattached", "resource_id": acl["Name"] + " (CloudFront)",
                    "evidence": {}, "est_monthly_usd": None})   # rule count not fetched

ga, cwga = boto3.client("globalaccelerator", region_name="us-west-2"), boto3.client("cloudwatch", region_name="us-west-2")
accs, tok = [], None
while True:
    r = ga.list_accelerators(MaxResults=100, **({"NextToken": tok} if tok else {}))
    accs += r["Accelerators"]; tok = r.get("NextToken")
    if not tok: break
for a in accs:
    n_ep = sum(len(g.get("EndpointDescriptions", []))
               for l in ga.list_listeners(AcceleratorArn=a["AcceleratorArn"])["Listeners"]
               for g in ga.list_endpoint_groups(ListenerArn=l["ListenerArn"])["EndpointGroups"])
    pts = cwga.get_metric_statistics(Namespace="AWS/GlobalAccelerator", MetricName="ProcessedBytesIn",
        Dimensions=[{"Name": "Accelerator", "Value": a["AcceleratorArn"].split("/")[-1]}],
        StartTime=NOW - dt.timedelta(days=14), EndTime=NOW, Period=86400, Statistics=["Sum"])["Datapoints"]
    sent = sum(p["Sum"] for p in pts)
    if n_ep == 0 or (pts and sent < 1_000_000):
        out.append({"check": "ga-idle", "resource_id": a["Name"],
            "evidence": {"endpoints": n_ep, "bytes_in_14d": int(sent), "enabled": a["Enabled"]}, "est_monthly_usd": 18.25})
    elif not pts:   # metric missing: do not call it idle
        out.append({"check": "ga-traffic-unknown", "resource_id": a["Name"],
            "evidence": {"endpoints": n_ep}, "est_monthly_usd": None})
global_results = out
```

Global Accelerator also drives charges elsewhere (VPC / IPv4 in us-west-2,
data-transfer premium): see `aws-billed-vs-existing` and
`aws-data-transfer-profiler`.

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
