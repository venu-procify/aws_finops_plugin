# Per-service drill-down playbooks

For the services that appear most often in the top 10 of the AWS bill,
here's what to look for *after* running the `aws-cost-deep-dive` queries, and which
skill to route to next.

Treat this as a cheat-sheet, not a substitute for reading the actual
numbers. Every account is different.

---

## Amazon Elastic Compute Cloud - Compute  (the "EC2 instance-hours" line)

**What's in it**: strictly compute time — the per-instance-hour charge.
Does not include EBS, data transfer, or snapshots; those live in
`EC2 - Other`.

**Usage types to know**:

| Usage type | What it means |
|---|---|
| `BoxUsage:<type>` | On-demand instance-hours for that instance type. |
| `SpotUsage:<type>` | Spot instance-hours. |
| `HeavyUsage:<type>` / `MediumUsage:<type>` | RI coverage (a cost, offset by SP/RI discount on the same bill). |
| `DedicatedUsage:<type>` | Dedicated hosts / instances. |

**Common wins**:

- Long tail of t2 / t3 / m4 instance-hours → rightsize or move to Graviton
  (`m7g`, `c7g`). Route to `aws-cost-optimizer`.
- Large `BoxUsage:*` share with no `SpotUsage:*` → candidate for Spot on
  batch / non-prod.
- Significant `HeavyUsage:*` without matching `SpotUsage:*` means RIs are
  being burned on rigid workloads; consider Savings Plans for flexibility.

**Next skill**: `aws-cost-optimizer` for rightsizing recs.

---

## EC2 - Other  (the "everything else EC2" line — frequently top 3)

**What's in it**: EBS volumes/snapshots, NAT Gateway hours+bytes,
inter-region data transfer, inter-AZ data transfer, EIPs.

**Usage types to know**:

| Usage type | What it means |
|---|---|
| `EBS:VolumeUsage.<type>` | Per-GB-month for the volume (gp3 / gp2 / io2 / etc). |
| `EBS:SnapshotUsage` | Snapshot storage (GB-month). |
| `EBS:VolumeP-IOPS.io2` / `VolumeP-Throughput.gp3` | Provisioned IOPS / throughput. |
| `NatGateway-Hours` | Fixed NAT hourly ($0.045/h us-east-1). |
| `NatGateway-Bytes` | NAT data processing ($0.045/GB). |
| `DataTransfer-Regional-Bytes` | Cross-AZ data transfer. |
| `DataTransfer-Out-Bytes` | Egress to internet. |
| `<region1>-<region2>-AWS-Out-Bytes` | Inter-region transfer. |
| `ElasticIP:IdleAddress` | EIP not attached to a running instance. |

**Common wins**:

- `NatGateway-Bytes` > $500/mo → `aws-data-transfer-profiler`, consider
  Gateway VPC Endpoints for S3/DynamoDB.
- Large `EBS:SnapshotUsage` → check for stale snapshots of deleted
  volumes → `aws-waste-hunter`.
- `EBS:VolumeUsage.gp2` dominant → migration to gp3 is ~20% cheaper at
  same performance.

**Next skill**: `aws-data-transfer-profiler` and/or `aws-waste-hunter`.

---

## Amazon Simple Storage Service  (S3)

**Usage types to know**:

| Usage type | What it means |
|---|---|
| `TimedStorage-ByteHrs` | Standard storage (GB-hour → GB-month). |
| `TimedStorage-IA-ByteHrs` | Standard-IA. |
| `TimedStorage-GlacierByteHrs` / `-GIRByteHrs` | Glacier Flexible / Instant Retrieval. |
| `TimedStorage-DeepArchiveByteHrs` | Glacier Deep Archive. |
| `Requests-Tier1` | PUT / COPY / POST / LIST (pricey). |
| `Requests-Tier2` | GET / SELECT. |
| `DataTransfer-Out-Bytes` | Egress to internet. |
| `Inventory-ObjectsListed` | Inventory reports. |

**Common wins**:

- A lot of `TimedStorage-ByteHrs` with little movement to IA/Glacier →
  enable lifecycle rules / Intelligent-Tiering.
- Large `Requests-Tier1` on a bucket used mostly for reads → check
  whether a workload is re-uploading instead of caching.

**Next skill**: `aws-waste-hunter` (for old / orphan buckets),
`aws-cost-optimizer` (lifecycle advisories).

---

## Amazon Relational Database Service (RDS / Aurora)

**Usage types**:

| Usage type | What it means |
|---|---|
| `InstanceUsage:db.<type>` | RDS instance-hours. |
| `Multi-AZUsage:db.<type>` | Multi-AZ (2x price). |
| `Aurora:ServerlessUsage` | Aurora Serverless v2 ACU-hours. |
| `Aurora:StorageUsage` | Aurora storage (pay per GB-month). |
| `RDS:GP2-Storage` / `GP3-Storage` / `PIOPS-Storage` | EBS-equivalent. |
| `RDS:ChargedBackupUsage` | Backup storage beyond free allotment. |
| `BackupUsage` | Manual snapshots. |

**Common wins**:

- Oversized `InstanceUsage:db.r*` → Compute Optimizer now covers RDS
  (Dec 2023+). Route to `aws-cost-optimizer`.
- `Multi-AZUsage` on non-prod → confirm that's intentional.
- Large `BackupUsage` → check retention policy + cross-region copies.

---

## AWS Lambda

**Usage types**:

| Usage type | What it means |
|---|---|
| `Lambda-GB-Second` | Compute (memory × duration). |
| `Request` | Number of invocations. |
| `Lambda-Edge-GB-Second` / `Request-Edge` | Lambda@Edge. |
| `Lambda-Provisioned-Concurrency` | Provisioned concurrency (pay even when idle). |
| `Lambda-Storage-Duration` | Ephemeral /tmp beyond 512 MB. |

**Common wins**:

- `GB-Second` dominates over `Request` → memory is overprovisioned
  **or** duration is too long. Compute Optimizer flags this.
- Provisioned concurrency enabled and `Lambda-Provisioned-Concurrency`
  is large → is the traffic steady enough to justify it?

---

## Amazon CloudWatch

**Usage types**:

| Usage type | What it means |
|---|---|
| `DataProcessing-Bytes` | **Log ingest** — $0.50/GB us-east-1, often the biggest line. |
| `TimedStorage-ByteHrs` | Log retention. |
| `CW:MetricMonitorUsage` | Custom metrics. |
| `CW:AlarmMonitorUsage` | Alarms. |
| `CW:Requests` | PutMetricData, GetMetricStatistics requests. |

**Common wins**:

- Any log group without retention → route to `aws-waste-hunter`.
- High `DataProcessing-Bytes` from one log group → sample / filter logs
  at source.

---

## Amazon DynamoDB

**Usage types**:

| Usage type | What it means |
|---|---|
| `WriteCapacityUnit-Hrs` / `ReadCapacityUnit-Hrs` | Provisioned capacity. |
| `PayPerRequestThroughput` (WriteRequestUnits / ReadRequestUnits) | On-demand. |
| `TimedStorage-ByteHrs` | Storage. |
| `DataExport-Bytes` | Export to S3. |
| `TimedBackupStorage-ByteHrs` | PITR / on-demand backups. |

**Common wins**:

- Provisioned tables with auto-scaling off and headroom > 3x → switch
  to on-demand or tune auto-scaling.
- Predictable traffic on on-demand tables → switch to provisioned with
  reserved capacity.

---

## Key / easy-to-miss services

- **KMS**: `Requests-Encrypted*` — every Encrypt/Decrypt is a chargeable
  API call. S3 SSE-KMS with small objects can be expensive.
- **NAT per-AZ on multi-AZ ASG**: if you see three `NatGateway-Hours`
  line items, you've got one per AZ — by design, but verify needed.
- **Secrets Manager**: $0.40/month per secret — orphaned secrets add up.
- **VPC Endpoints**: `VpcEndpoint-Hours` for interface endpoints.
  Gateway endpoints (S3/DDB) are free.
- **CloudFront**: `DataTransfer-Out-Bytes` is almost always dominant;
  consider origin shield if origin transfer is also large.
- **ElastiCache**: `NodeUsage:<type>`.
- **OpenSearch / Elasticsearch Service**: `ES:InstanceHour.*`,
  `ES:Storage-GB-Hours`.

---

## Security and operations services (usage-priced)

These are small individually and easy to forget. Pull the service's usage
types with the deep dive, then use the drivers below. Do not guess usage-type
strings: read them from the result.

### AWS Config
- **Driver**: configuration items recorded (every change to every recorded
  resource) and rule evaluations. Recording **all** resource types
  continuously in busy accounts is the usual cause of a large bill.
- **Check**: recorder scope (all resources vs selected), number of rules, and
  whether global resource types are recorded in more than one region.
- **Route**: `aws-billed-vs-existing` if the recorder is in an unexpected region.

### Amazon GuardDuty
- **Driver**: volume analysed (CloudTrail management and S3 data events,
  VPC flow logs, DNS logs, plus optional protection plans: S3, EKS, Malware,
  RDS, Lambda).
- **Check**: which protection plans are enabled and whether every region has
  it on; a sudden jump usually follows a new data source or a busy S3 bucket.

### Amazon Inspector
- **Driver**: per-instance, per-image and per-Lambda scanning. Charges scale
  with the number of scanned resources and rescans (new container images).
- **Check**: ECR repositories with continuous scanning and many pushes.

### AWS CloudTrail
- **Driver**: first management-event trail is free; extra trails, data events
  and CloudTrail Lake are billed per event.
- **Check**: duplicate trails, data-event selectors on busy S3 buckets.
  Also look at the S3 bucket storing the trail (`aws-s3-audit`).

### AWS WAF
- **Driver**: per web ACL ($5/month), per rule and rule group, per million
  requests, plus **Marketplace managed rule groups** billed through
  AWS Marketplace (for example third-party rule sets).
- **Check**: ACLs attached to nothing (`aws-waste-hunter`), rule counts,
  Marketplace rule subscriptions (`aws-billed-vs-existing` billing-entity view).

### AWS Global Accelerator
- **Driver**: fixed hourly fee per accelerator plus a data-transfer premium
  per GB. Side effects appear in other services and regions (VPC / public
  IPv4 lines in us-west-2, where the control plane lives).
- **Check**: endpoint groups with no endpoints, accelerators with no traffic
  (`aws-waste-hunter`); region split in `aws-cost-snapshot`.

### Amazon SES and AWS End User Messaging (SMS / Pinpoint)
- **Driver**: SES per 1,000 emails and attachments; SMS per message and per
  provisioned phone number / sender ID. Charges can appear with no numbers
  provisioned if messages were sent via a quickstart config set.
- **Check**: usage types by country for SMS; quickstart bucket and config
  sets. Route unexplained SMS charges to `aws-billed-vs-existing`.

### AWS Backup
- **Driver**: warm storage per GB-month by resource type (EBS, EFS, RDS,
  S3, ...), restore and cross-region copy.
- **Check**: recovery points without expiry, plans with retention far above
  need, duplicate plans backing up the same resource (`aws-waste-hunter`).

### Amazon EFS
- **Driver**: GB-month by storage class (Standard vs Infrequent Access vs
  Archive), provisioned throughput, requests for IA reads.
- **Check**: lifecycle policy to IA, idle file systems, provisioned
  throughput set higher than used (`aws-waste-hunter`).

### AWS Marketplace
- **Driver**: third-party AMI hours, SaaS and managed rule subscriptions,
  billed by the vendor through AWS.
- **Check**: `BILLING_ENTITY = AWS Marketplace` in the snapshot; review
  subscriptions in the console (the API cannot list them).
