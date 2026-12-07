# Cloud Security Project — session artifacts

[LLM] Written by an AI assistant. Comment-authorship convention: `../../CONVENTIONS.md`

Working files created during the Cloud Security lab session (account 730335520793,
region us-east-1). They are the inputs handed to the AWS CLI — policy documents,
table DDL, config payloads — not deployable CloudFormation templates.

Unique ID used throughout: `04fdce1e021df5d2d`.

## s3/

| File | What it configures |
|---|---|
| `data-bucket-policy.json` | `data-bucket` bucket policy: `s3:*` Allow for `role/voclabs`, `user/paulo`, `user/sofia` via `ArnEquals aws:PrincipalArn`, plus `s3:*` Deny via `ArnNotEquals` for everyone else |
| `s3-objects-access-log-policy.json` | Lets `logging.s3.amazonaws.com` write access logs, scoped by `aws:SourceArn` + `aws:SourceAccount` |
| `s3-inventory-bucket-policy.json` | Lets `s3.amazonaws.com` deliver inventory reports to `s3-inventory-…` |
| `data-bucket-encryption-sse-kms.json` | Default bucket encryption → SSE-KMS with `MyKMSKey` |
| `data-bucket-server-access-logging.json` | `put-bucket-logging` payload (target `s3-objects-access-log-…`, prefix `data-bucket/`) |
| `data-bucket-inventory-config.json` | Weekly inventory, all versions, Parquet, all six optional metadata fields (Size, LastModifiedDate, StorageClass, ETag, IsMultipartUploaded, EncryptionStatus) |

## data/

Test objects used in the labs: `myfile.txt` (`hello world`), `customer-data.csv`
(CloudTrail PutObject/GetObject target), `loan-data.csv` (SSE-KMS object).

## athena/

| File | Purpose |
|---|---|
| `bucket_logs.sql` | `default.bucket_logs` over `s3://s3-objects-access-log-…/` — 26 columns, `RegexSerDe`, reads S3 server access logs |
| `cloudtrail_logs.sql` | **Working** `default.cloudtrail_logs` — 23 columns, `CloudTrailSerde`, over `s3://cloudtrail-logs-…/AWSLogs/730335520793/CloudTrail/` |
| `cloudtrail_logs-attempt-26-col.sql` | Earlier attempt with three extra columns (`vpcendpointaccountid`, `eventcategory`, `addendum`). Kept for reference: `SELECT *` fails on it because `CloudTrailSerde` has no such fields |

## kms/

| File | Purpose |
|---|---|
| `kms-policy-initial.json` | `MyKMSKey` policy as created: root delegation, key administrators (`voclabs`), key users (`voclabs`) |
| `kms-policy-with-sofia.json` | Same, with `user/sofia` added to the `Allow use of the key` principal list |

## cloudtrail/

`cloudtrail-logs-bucket-policy.json` — delivery policy for `cloudtrail.amazonaws.com`
(`s3:GetBucketAcl`, `s3:PutObject` on `AWSLogs/730335520793/*`). Required: the bucket had
no policy, and the console normally creates this silently.

## network-firewall/

| File | Purpose |
|---|---|
| `firewall-policy-empty.json` | Pass-through policy (stateless `aws:forward_to_sfe`, no rule groups) |
| `firewall-policy-with-rulegroup.json` | Same plus `StatefulRuleGroupReferences` → `NetworkFirewallVPCRuleGroup` |
| `rulegroup-5-rules.json` | The five Suricata rules: drop tcp/8080; pass tcp/80, /22, /443; pass icmp |
| `logging-both-one-call-attempt.json` | Shows the API limitation — sending both destinations in one call is rejected |
| `logging-alert-only.json` | Intermediate call needed to add destinations one at a time |
| `logging-alert-and-flow.json` | Final ALERT + FLOW config pointing at `NetworkFirewallVPCLogs` |

Note: the firewall, its policy, the rule group and `NetworkFirewallVPCLogs` were all
deleted in the section cleanup task.

## nacl/

| File | Purpose |
|---|---|
| `inbound-deny-all.json` | Rule 100 flipped to Deny (demonstrates subnet-level blocking) |
| `inbound-allow-ssh-22.json` | Rule 100 narrowed to `tcp/22` |
| `inbound-allow-http-80.json` | Rule 90 added, `tcp/80` from `0.0.0.0/0` |

All three target `acl-00dc588b3eb364444` (default NACL on `WebServerSubnet`, `LabVPC`).

## aws-config/

| File | Purpose |
|---|---|
| `aws-config-delivery-bucket-policy.json` | Lets `config.amazonaws.com` deliver to `aws-config-…` (`GetBucketAcl`, `ListBucket`, `PutObject`) |
| `remediation-manual.json` | Working remediation config: `AWS-ConfigureS3BucketLogging`, `Automatic: false`, canonical-user grantee, target `s3-objects-access-log-…`, `AutomationAssumeRole` = `SSMAutomationRole` |
| `remediation-attempt-targetidentifier.json` | Earlier attempt — rejected, the field is `TargetId`, not `TargetIdentifier` |

## Caveats

* `yml-checker/check.py` scans every `.json`/`.yml` under the repo and will parse these
  files as CloudFormation templates, producing findings. Scope the checker to the real
  templates instead, e.g. `python yml-checker/check.py root.yml CFTemplateNetwork.yml CFTemplateCompute.yml`.
* Several JSON files are API request payloads (e.g. `logging.json`, `nacl/*.json`) with no
  `AWSTemplateFormatVersion` and no `Resources` section — they are not deployable as-is;
  each maps to a specific `aws` CLI call, e.g.
  `aws s3api put-bucket-logging --bucket … --bucket-logging-status file://…`.
