"""The operator permission set's policy covers every AWS call the console makes -- and nothing it should not.

The scan reads the console's own source (and the pipeline modules it drives through cv.mod) for AWS-shaped method
calls: every call must map to an action the policy allows, an action kept for the Admin permission set, or a call
that needs no permission. A new AWS call without a policy line fails here, before it fails at a real sign-in.
"""
import json
import re
from pathlib import Path

import pytest

from gsconsole.services.iam_policy import env_from_worker_aws, operator_policy

ROOT = Path(__file__).resolve().parents[1] / "gsconsole"
CV = Path(r"D:\Gamescope\CV\pipeline")
CV_MODULES = ("match_store.py", "match_worker.py", "fetch_crops.py", "hitl_queue.py", "fixture_upload.py")

W = {"region": "us-east-1", "store": "s3://hub-bucket-123456789012/matches",
     "queues": {"camera": "https://sqs.us-east-1.amazonaws.com/123456789012/gamescope-camera",
                "fuse": "https://sqs.us-east-1.amazonaws.com/123456789012/gamescope-fuse",
                "dlq": "https://sqs.us-east-1.amazonaws.com/123456789012/gamescope-dlq"}}

# boto3 method -> the IAM action it needs
ACTION = {
    "generate_presigned_url": "s3:GetObject", "head_object": "s3:GetObject", "get_object": "s3:GetObject",
    "download_file": "s3:GetObject", "put_object": "s3:PutObject", "upload_file": "s3:PutObject",
    "list_objects_v2": "s3:ListBucket", "head_bucket": "s3:ListBucket",
    "get_public_access_block": "s3:GetBucketPublicAccessBlock",
    "get_bucket_lifecycle_configuration": "s3:GetLifecycleConfiguration",
    "send_message": "sqs:SendMessage", "get_queue_attributes": "sqs:GetQueueAttributes",
    "receive_message": "sqs:ReceiveMessage", "delete_message": "sqs:DeleteMessage",
    "change_message_visibility": "sqs:ChangeMessageVisibility",
    "get_queue_url": "sqs:GetQueueUrl",
    "describe_auto_scaling_groups": "autoscaling:DescribeAutoScalingGroups",
    "create_auto_scaling_group": "autoscaling:CreateAutoScalingGroup",
    "update_auto_scaling_group": "autoscaling:UpdateAutoScalingGroup",
    "describe_instances": "ec2:DescribeInstances", "describe_security_groups": "ec2:DescribeSecurityGroups",
    "describe_subnets": "ec2:DescribeSubnets", "describe_vpcs": "ec2:DescribeVpcs",
    "describe_images": "ec2:DescribeImages", "describe_launch_templates": "ec2:DescribeLaunchTemplates",
    "describe_launch_template_versions": "ec2:DescribeLaunchTemplateVersions",
    "describe_instance_type_offerings": "ec2:DescribeInstanceTypeOfferings",
    "describe_spot_price_history": "ec2:DescribeSpotPriceHistory",
    "get_spot_placement_scores": "ec2:GetSpotPlacementScores", "run_instances": "ec2:RunInstances",
    "get_role": "iam:GetRole", "get_instance_profile": "iam:GetInstanceProfile",
    "list_attached_role_policies": "iam:ListAttachedRolePolicies", "list_role_policies": "iam:ListRolePolicies",
    "create_secret": "secretsmanager:CreateSecret", "put_secret_value": "secretsmanager:PutSecretValue",
    "put_parameter": "ssm:PutParameter", "describe_parameters": "ssm:DescribeParameters",
    "get_service_quota": "servicequotas:GetServiceQuota", "get_products": "pricing:GetProducts",
    "assume_role": "sts:AssumeRole", "copy_object": "s3:PutObject",
}
ADMIN_ONLY = {"put_role_policy", "attach_role_policy"}           # the environment check's two fixes
NO_PERMISSION = {"get_caller_identity", "register_client", "start_device_authorization", "create_token",
                 "get_role_credentials", "get_paginator"}
# non-AWS helpers with AWS-shaped names, and a box-side call the console never makes
NOT_CONSOLE = {"delete_object",
               "create_task", "delete_cookie", "get_current_head", "get_current_revision", "get_ffmpeg_exe",
               "send_signal"}                                     # Popen.send_signal: the calibration tool's stop
VERBS = re.compile(r"\.((?:describe|get|put|list|create|update|delete|run|terminate|send|attach|assume|generate|head|"
                   r"start|register|upload|download|change|receive|purge|modify|copy|tag)_[a-z0-9_]+)\(")


def _sources():
    files = list(ROOT.rglob("*.py"))
    files += [CV / m for m in CV_MODULES if (CV / m).is_file()]
    return files


def _defined(files):
    out = set()
    for f in files:
        out |= set(re.findall(r"def ([a-z_0-9]+)\(", f.read_text(encoding="utf-8", errors="replace")))
    return out


def _actions(policy):
    acts = set()
    for st in policy["Statement"]:
        a = st["Action"]
        acts |= set([a] if isinstance(a, str) else a)
    return acts


def test_every_aws_call_is_covered():
    files = [f for f in _sources() if "migrations" not in f.parts]
    defined = _defined(_sources())
    calls = set()
    for f in files:
        calls |= set(VERBS.findall(f.read_text(encoding="utf-8", errors="replace")))
    aws = {c for c in calls if c not in defined} - NO_PERMISSION - NOT_CONSOLE
    unknown = sorted(c for c in aws if c not in ACTION and c not in ADMIN_ONLY)
    assert not unknown, f"AWS-shaped calls with no policy mapping (add them to ACTION + iam_policy): {unknown}"
    allowed = _actions(operator_policy(env_from_worker_aws(W)))
    missing = sorted({ACTION[c] for c in aws if c in ACTION} - allowed)
    assert not missing, f"the operator policy does not allow: {missing}"
    assert {"run_instances", "put_object", "send_message", "create_secret"} <= aws      # the scan sees real calls


def test_policy_shape_and_limits():
    p = operator_policy(env_from_worker_aws(W))
    acts = _actions(p)
    assert not any(a.startswith("iam:") and a not in {"iam:PassRole", "iam:GetRole", "iam:GetInstanceProfile",
                                                      "iam:ListAttachedRolePolicies", "iam:ListRolePolicies"}
                   for a in acts)                                       # no IAM writes
    assert "secretsmanager:GetSecretValue" not in acts                 # write-only secrets
    assert not any(a.endswith(("DeleteObject", "TerminateInstances", "DeleteAutoScalingGroup")) for a in acts)
    assert not any("*" in a for a in acts)                             # no wildcard actions
    text = json.dumps(p)
    assert "123456789012" in text and "hub-bucket-123456789012" in text and "gamescope-fuse" in text
    pass_role = next(s for s in p["Statement"] if s["Sid"] == "PassFleetRoles")
    assert pass_role["Resource"] == ["arn:aws:iam::123456789012:role/gamescope-worker",
                                     "arn:aws:iam::123456789012:role/gamescope-ingest"]
    assert len(text) < 32768                                           # Identity Center inline policy limit
    with pytest.raises(ValueError, match="bucket"):
        operator_policy(env_from_worker_aws({"region": "us-east-1"}))


def test_the_console_takes_messages_from_the_dead_letter_queue_only():
    p = operator_policy(env_from_worker_aws(W))
    takes = {"sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"}
    for st in p["Statement"]:
        if takes & set(st["Action"] if isinstance(st["Action"], list) else [st["Action"]]):
            assert st["Resource"] == "arn:aws:sqs:us-east-1:123456789012:gamescope-dlq"
    # capture-2: and from the phones' uploads queue, when the environment names one
    p = operator_policy(env_from_worker_aws(W, capture_bucket="cap-123456789012",
                                            capture_queue="https://sqs.us-east-1.amazonaws.com/123456789012/gamescope-capture-events"))
    taken = sorted(st["Resource"] for st in p["Statement"]
                   if takes & set(st["Action"] if isinstance(st["Action"], list) else [st["Action"]]))
    assert taken == ["arn:aws:sqs:us-east-1:123456789012:gamescope-capture-events",
                     "arn:aws:sqs:us-east-1:123456789012:gamescope-dlq"]
    put = next(st for st in p["Statement"] if st["Sid"] == "CaptureProcessing")
    assert all(r.endswith("/processing.json") for r in put["Resource"])          # the phones' files are read only
    assert {"autoscaling:SetInstanceProtection", "autoscaling:SuspendProcesses"} <= _actions(p)


def test_policy_endpoint(signed_in):
    from gsconsole import db, models
    with db.session() as s:
        env = s.query(models.Environment).first()
        env.region, env.queue_fuse = "us-east-1", W["queues"]["fuse"]
        eid = env.id
    p = signed_in.get(f"/api/environments/{eid}/operator-policy").json()
    assert p["Version"] == "2012-10-17"
    assert "arn:aws:s3:::gamescope-test/*" in json.dumps(p)


def test_start_url_pasted_from_the_address_bar(client):
    """The portal's address bar shows '.../start/#'; Identity Center registers '.../start' and refuses the rest."""
    client.headers["x-console"] = "1"
    body = {"name": "org", "region": "us-east-1", "auth_mode": "sso",
            "sso_start_url": " https://example.awsapps.com/start/# ", "sso_region": " eu-west-2 ",
            "sso_account_id": "123456789012", "sso_role_name": " SomeSet "}
    for bad in ({"sso_start_url": "example.awsapps.com/start"}, {"sso_region": "London"}, {"sso_account_id": "1234"}):
        r = client.post("/api/environments", json={**body, **bad})      # refused before anything is created
        assert r.status_code == 400, (bad, r.text)
    r = client.post("/api/environments", json=body)
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["sso_start_url"], e["sso_region"], e["sso_role_name"]) == \
        ("https://example.awsapps.com/start", "eu-west-2", "SomeSet")
