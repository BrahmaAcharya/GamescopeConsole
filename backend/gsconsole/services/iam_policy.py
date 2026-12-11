"""The GamescopeOperator permission set's policy, rendered from an environment.

Every statement maps to calls the console makes (services/fleet, envcheck, sources, sync, delivery, calibration,
review, re-runs through the pipeline's S3Store / SqsQueue). What it leaves out on purpose:
  - IAM writes (the environment check's two fixes put a role policy / attach a managed one): the Admin permission
    set does those once. An operator who could edit the ingest role could hand a box any power.
  - reading any secret (the console writes source credentials and never reads them back; the boxes read them
    through the ingest role).
  - deleting anything in the hub, terminating instances (the fleet shrinks by its desired count; boxes end
    themselves).
The account id, region, bucket, queue names and role names come from the environment, never from here.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

DEFAULTS = {"asg_name": "gamescope-fleet", "worker_role": "gamescope-worker", "ingest_role": "gamescope-ingest",
            "store_prefix": "matches"}


def env_from_worker_aws(w: dict, **over) -> SimpleNamespace:
    """An environment-shaped object from worker_aws.json (the fleet's own file) + overrides."""
    store = w.get("store", "")
    bucket, _, pre = store[5:].partition("/") if store.startswith("s3://") else ("", "", "")
    q = w.get("queues") or {}
    acct = ""
    for url in q.values():
        parts = url.rstrip("/").split("/")
        if len(parts) >= 2 and parts[-2].isdigit():
            acct = parts[-2]
            break
    d = dict(DEFAULTS, account_id=acct, region=w.get("region", ""), bucket=bucket, store_prefix=pre or "matches",
             queue_camera=q.get("camera"), queue_fuse=q.get("fuse"), queue_dlq=q.get("dlq"))
    d.update({k: v for k, v in over.items() if v})
    return SimpleNamespace(**d)


def _queue_name(url: str | None) -> str | None:
    return url.rstrip("/").rsplit("/", 1)[-1] if url else None


def operator_policy(env) -> dict:
    acct, region, bucket = env.account_id, env.region, env.bucket
    missing = [k for k, v in (("account id", acct), ("region", region), ("bucket", bucket)) if not v]
    if missing:
        raise ValueError("the environment needs " + ", ".join(missing) + " before its policy can be written")
    queues = [n for n in (_queue_name(getattr(env, f"queue_{k}", None)) for k in ("camera", "fuse", "dlq")) if n]
    roles = [getattr(env, "worker_role", None) or DEFAULTS["worker_role"],
             getattr(env, "ingest_role", None) or DEFAULTS["ingest_role"]]
    asg = getattr(env, "asg_name", None) or DEFAULTS["asg_name"]
    here = {"StringEquals": {"aws:RequestedRegion": region}}
    st = [
        {"Sid": "HubBucket", "Effect": "Allow",
         "Action": ["s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketPublicAccessBlock",
                    "s3:GetLifecycleConfiguration"],
         "Resource": f"arn:aws:s3:::{bucket}"},
        {"Sid": "HubObjects", "Effect": "Allow",
         "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
         "Resource": f"arn:aws:s3:::{bucket}/*"},
        {"Sid": "ListSourceBuckets", "Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": "arn:aws:s3:::*"},
        {"Sid": "Queues", "Effect": "Allow",
         "Action": ["sqs:SendMessage", "sqs:GetQueueAttributes", "sqs:GetQueueUrl"],
         "Resource": [f"arn:aws:sqs:{region}:{acct}:{n}" for n in queues] or f"arn:aws:sqs:{region}:{acct}:gamescope-*"},
        {"Sid": "DeadLetters", "Effect": "Allow",
         "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"],
         "Resource": f"arn:aws:sqs:{region}:{acct}:{_queue_name(getattr(env, 'queue_dlq', None)) or 'gamescope-dlq'}"},
        {"Sid": "FleetGroup", "Effect": "Allow",
         "Action": ["autoscaling:CreateAutoScalingGroup", "autoscaling:UpdateAutoScalingGroup",
                    "autoscaling:CreateOrUpdateTags", "autoscaling:SetInstanceProtection",
                    "autoscaling:SuspendProcesses"],
         "Resource": f"arn:aws:autoscaling:{region}:{acct}:autoScalingGroup:*:autoScalingGroupName/{asg}"},
        {"Sid": "ReadFleet", "Effect": "Allow",
         "Action": ["autoscaling:DescribeAutoScalingGroups", "ec2:DescribeInstances", "ec2:DescribeSecurityGroups",
                    "ec2:DescribeSubnets", "ec2:DescribeVpcs", "ec2:DescribeImages", "ec2:DescribeLaunchTemplates",
                    "ec2:DescribeLaunchTemplateVersions", "ec2:DescribeInstanceTypeOfferings",
                    "ec2:DescribeSpotPriceHistory", "ec2:GetSpotPlacementScores",
                    "servicequotas:GetServiceQuota", "pricing:GetProducts", "ssm:DescribeParameters"],
         "Resource": "*"},
        {"Sid": "LaunchBoxes", "Effect": "Allow", "Action": ["ec2:RunInstances"], "Resource": "*", "Condition": here},
        {"Sid": "TagAtLaunch", "Effect": "Allow", "Action": ["ec2:CreateTags"], "Resource": "*",
         "Condition": {"StringEquals": {"ec2:CreateAction": "RunInstances", "aws:RequestedRegion": region}}},
        {"Sid": "PassFleetRoles", "Effect": "Allow", "Action": ["iam:PassRole"],
         "Resource": [f"arn:aws:iam::{acct}:role/{r}" for r in roles]},
        {"Sid": "CheckFleetRoles", "Effect": "Allow",
         "Action": ["iam:GetRole", "iam:ListAttachedRolePolicies", "iam:ListRolePolicies", "iam:GetInstanceProfile"],
         "Resource": [f"arn:aws:iam::{acct}:role/{r}" for r in roles]
         + [f"arn:aws:iam::{acct}:instance-profile/{r}" for r in roles]},
        {"Sid": "WriteSourceSecrets", "Effect": "Allow",
         "Action": ["secretsmanager:CreateSecret", "secretsmanager:PutSecretValue", "secretsmanager:TagResource",
                    "secretsmanager:DescribeSecret"],
         "Resource": f"arn:aws:secretsmanager:{region}:{acct}:secret:gamescope/*"},
        {"Sid": "WriteAppLogin", "Effect": "Allow", "Action": ["ssm:PutParameter"],
         "Resource": f"arn:aws:ssm:{region}:{acct}:parameter/gamescope/app-login"},
        {"Sid": "ClientSourceRoles", "Effect": "Allow", "Action": ["sts:AssumeRole"],
         "Resource": "arn:aws:iam::*:role/*", "Condition": {"Null": {"sts:ExternalId": "false"}}},
    ]
    cap = getattr(env, "capture_bucket", None)                 # the phones' uploads (capture-2)
    if cap:
        st += [
            {"Sid": "CaptureBucket", "Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": f"arn:aws:s3:::{cap}"},
            {"Sid": "CaptureRead", "Effect": "Allow", "Action": ["s3:GetObject"],
             "Resource": [f"arn:aws:s3:::{cap}/capture/*", f"arn:aws:s3:::{cap}/capture-test/*"]},
            {"Sid": "CaptureProcessing", "Effect": "Allow", "Action": ["s3:PutObject"],
             "Resource": [f"arn:aws:s3:::{cap}/capture/*/processing.json",
                          f"arn:aws:s3:::{cap}/capture-test/*/processing.json"]},
        ]
        q = _queue_name(getattr(env, "capture_queue", None))
        if q:
            st.append({"Sid": "CaptureEvents", "Effect": "Allow",
                       "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"],
                       "Resource": f"arn:aws:sqs:{region}:{acct}:{q}"})
    return {"Version": "2012-10-17", "Statement": st}


ARN_USER = re.compile(r"arn:aws:iam::\d{12}:user/[\w+=,.@/-]+")
ARN_ROLE = re.compile(r"arn:aws:iam::\d{12}:role/[\w+=,.@/-]+")


def role_trust_policy(user_arn: str) -> dict:
    """The operator role's trust policy (IAM user + MFA sign-in): exactly one IAM user, and only with MFA."""
    if not ARN_USER.fullmatch(user_arn or ""):
        raise ValueError("the user ARN looks like arn:aws:iam::<account>:user/<name>")
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "OnlyTheConsoleUserWithMfa", "Effect": "Allow", "Principal": {"AWS": user_arn},
         "Action": "sts:AssumeRole", "Condition": {"Bool": {"aws:MultiFactorAuthPresent": "true"}}}]}


def user_policy(role_arn: str) -> dict:
    """The IAM user's only permission: assume the operator role (whose trust policy then demands the MFA code)."""
    if not ARN_ROLE.fullmatch(role_arn or ""):
        raise ValueError("the role ARN looks like arn:aws:iam::<account>:role/<name>")
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "OnlyAssumeTheOperatorRole", "Effect": "Allow", "Action": "sts:AssumeRole", "Resource": role_arn}]}
