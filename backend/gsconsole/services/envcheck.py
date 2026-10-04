"""Environment checks: is the fleet's AWS side in place? Read-only, except the explicit fixes below.

Mirrors what `cloud/match/fleet.ps1 -Action init` creates: the hub bucket (+ lifecycle), the camera / fusion /
dead-letter queues, the worker + ingest roles and instance profiles, the launch template on the baked image.
"""
from __future__ import annotations

import json

from botocore.exceptions import ClientError

SPOT_G_QUOTA = ("ec2", "L-3819A6DF")        # All G and VT Spot Instance Requests (vCPUs)
OD_G_QUOTA = ("ec2", "L-DB2E81BA")          # Running On-Demand G and VT instances (vCPUs)
SECRETS_POLICY = "gamescope-ingest-secrets"


def _err(e: Exception) -> str:
    if isinstance(e, ClientError):
        er = e.response.get("Error", {})
        return f"{er.get('Code')}: {er.get('Message')}"
    return str(e)


def item(key, label, state, detail="", fix=None, command=None):
    return {"key": key, "label": label, "state": state, "detail": detail, "fix": fix, "command": command}


def queue_name(url_or_name: str | None, default: str) -> str:
    if not url_or_name:
        return default
    return url_or_name.rstrip("/").rsplit("/", 1)[-1]


def run_checks(env, sess) -> dict:
    region = env.region
    out = []
    init_cmd = f".\\cloud\\match\\fleet.ps1 -Action init -Rig <match folder>\\rig.json"
    # identity
    try:
        ident = sess.client("sts").get_caller_identity()
        acct = ident["Account"]
        st = "ok" if not env.account_id or env.account_id == acct else "error"
        out.append(item("identity", "Signed-in account", st, f"{ident['Arn']} (account {acct})"
                        + ("" if st == "ok" else f" -- this environment expects {env.account_id}")))
    except Exception as e:         # noqa: BLE001
        out.append(item("identity", "Signed-in account", "error", _err(e)))
        return {"items": out}
    if env.auth_mode == "profile":
        out.append(item("signin", "Sign-in method", "warn",
                        "Long-lived keys from an AWS profile. Switch on IAM Identity Center and move this environment to it."))
    elif env.auth_mode == "mfa_role":
        out.append(item("signin", "Sign-in method", "ok",
                        "IAM user + MFA: the operator role's short-lived credentials (the interim until Identity Center)"))
    else:
        out.append(item("signin", "Sign-in method", "ok", "IAM Identity Center with short-lived credentials"))

    s3 = sess.client("s3", region_name=region)
    if env.bucket:
        try:
            s3.head_bucket(Bucket=env.bucket)
            det = []
            try:
                pab = s3.get_public_access_block(Bucket=env.bucket)["PublicAccessBlockConfiguration"]
                closed = all(pab.values())
                det.append("public access blocked" if closed else "public access NOT fully blocked")
            except ClientError:
                closed = False
                det.append("no public-access block")
            try:
                rules = s3.get_bucket_lifecycle_configuration(Bucket=env.bucket).get("Rules", [])
                exp = [r for r in rules if r.get("Status") == "Enabled" and r.get("Expiration", {}).get("Days")]
                det.append(f"expires matches/ after {exp[0]['Expiration']['Days']} days" if exp else "no expiry rule")
            except ClientError:
                det.append("no lifecycle rule")
            out.append(item("bucket", f"Hub bucket {env.bucket}", "ok" if closed else "warn", ", ".join(det)))
        except ClientError as e:
            out.append(item("bucket", f"Hub bucket {env.bucket}", "missing", _err(e), command=init_cmd))
    else:
        out.append(item("bucket", "Hub bucket", "missing", "no bucket set on this environment"))

    sqs = sess.client("sqs", region_name=region)
    for key, default in (("queue_camera", "gamescope-camera"), ("queue_fuse", "gamescope-fuse"), ("queue_dlq", "gamescope-dlq")):
        name = queue_name(getattr(env, key), default)
        try:
            url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
            a = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages",
                                                                       "ApproximateNumberOfMessagesNotVisible", "RedrivePolicy"])["Attributes"]
            det = f"{a.get('ApproximateNumberOfMessages')} waiting, {a.get('ApproximateNumberOfMessagesNotVisible')} in flight"
            out.append(item(key, f"Queue {name}", "ok", det))
            setattr(env, key, url)
        except ClientError as e:
            out.append(item(key, f"Queue {name}", "missing", _err(e), command=init_cmd))

    iam = sess.client("iam")
    for key, role in (("worker_role", env.worker_role), ("ingest_role", env.ingest_role)):
        try:
            iam.get_role(RoleName=role)
            iam.get_instance_profile(InstanceProfileName=role)
            out.append(item(key, f"Role {role}", "ok", "role + instance profile"))
        except ClientError as e:
            out.append(item(key, f"Role {role}", "missing", _err(e), command=init_cmd))
    try:
        names = iam.list_role_policies(RoleName=env.ingest_role).get("PolicyNames", [])
        has = SECRETS_POLICY in names
        out.append(item("secrets_access", "Ingest role can read console secrets", "ok" if has else "warn",
                        "reads gamescope/* in Secrets Manager and may assume a client's read-only role" if has else
                        "the ingest and delivery boxes cannot yet read secrets the console stores",
                        fix=None if has else "secrets_access"))
    except ClientError as e:
        out.append(item("secrets_access", "Ingest role can read console secrets", "error", _err(e)))
    out.append(session_manager_item(env, sess))

    ec2 = sess.client("ec2", region_name=region)
    try:
        lts = ec2.describe_launch_templates(LaunchTemplateNames=[env.launch_template])["LaunchTemplates"]
        v = ec2.describe_launch_template_versions(LaunchTemplateName=env.launch_template, Versions=["$Default"])["LaunchTemplateVersions"][0]
        data = v["LaunchTemplateData"]
        img = data.get("ImageId")
        det = f"version {v['VersionNumber']}, image {img}"
        st = "ok"
        if env.image_id and img != env.image_id:
            st, det = "warn", det + f" (environment says {env.image_id})"
        if data.get("KeyName"):
            det += f", SSH key pair {data['KeyName']}"
            st = "warn" if st == "ok" else st
        out.append(item("launch_template", f"Launch template {env.launch_template}", st, det))
        if not env.image_id and img:
            env.image_id = img
        _ = lts
    except ClientError as e:
        out.append(item("launch_template", f"Launch template {env.launch_template}", "missing", _err(e), command=init_cmd))
    if env.image_id:
        try:
            ims = ec2.describe_images(ImageIds=[env.image_id])["Images"]
            if ims:
                env.image_name = ims[0].get("Name")
                out.append(item("image", f"Machine image {env.image_id}", "ok" if ims[0]["State"] == "available" else "warn",
                                f"{ims[0].get('Name')} ({ims[0]['State']})"))
            else:
                out.append(item("image", f"Machine image {env.image_id}", "missing", "not found"))
        except ClientError as e:
            out.append(item("image", f"Machine image {env.image_id}", "error", _err(e)))
    try:
        sgs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [env.security_group or "gamescope-ssh"]}])["SecurityGroups"]
        if not sgs and env.security_group and env.security_group.startswith("sg-"):
            sgs = ec2.describe_security_groups(GroupIds=[env.security_group])["SecurityGroups"]
        if sgs:
            g = sgs[0]
            ssh = [r for p in g.get("IpPermissions", []) if p.get("ToPort") == 22 for r in p.get("IpRanges", [])]
            out.append(item("security_group", f"Security group {g['GroupName']}", "warn" if ssh else "ok",
                            f"{g['GroupId']}; " + (f"SSH open to {len(ssh)} address(es) -- not needed with Session Manager"
                                                   if ssh else "no SSH ingress")))
            env.security_group = g["GroupId"]
        else:
            out.append(item("security_group", "Security group", "missing", "gamescope-ssh not found", command=init_cmd))
    except ClientError as e:
        out.append(item("security_group", "Security group", "error", _err(e)))
    asg = sess.client("autoscaling", region_name=region)
    try:
        gs = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg_name])["AutoScalingGroups"]
        if gs:
            g = gs[0]
            out.append(item("asg", f"Fleet {env.asg_name}", "ok",
                            f"{len(g.get('Instances', []))} boxes, desired {g['DesiredCapacity']}, max {g['MaxSize']}"))
        else:
            out.append(item("asg", f"Fleet {env.asg_name}", "ok", "not created yet -- the first Start creates it"))
    except ClientError as e:
        out.append(item("asg", f"Fleet {env.asg_name}", "error", _err(e)))
    ssm = sess.client("ssm", region_name=region)
    try:
        ps = ssm.describe_parameters(ParameterFilters=[{"Key": "Name", "Option": "BeginsWith", "Values": ["/gamescope/"]}])["Parameters"]
        names = sorted(p["Name"] for p in ps)
        out.append(item("legacy_params", "Legacy SSM secrets", "warn" if names else "ok",
                        ("still in SSM: " + ", ".join(names) + " -- move them to Secrets Manager") if names else "none"))
    except ClientError as e:
        out.append(item("legacy_params", "Legacy SSM secrets", "error", _err(e)))
    out.append(quota_item(sess, region))
    return {"items": out, "account": acct}


def quota_item(sess, region) -> dict:
    try:
        q = quotas(sess, region)
        return item("quotas", "GPU quotas", "ok", f"spot G/VT {q['spot_vcpus']:.0f} vCPUs, on-demand G/VT {q['ondemand_vcpus']:.0f} vCPUs")
    except Exception as e:         # noqa: BLE001
        return item("quotas", "GPU quotas", "warn", _err(e))


def quotas(sess, region) -> dict:
    sq = sess.client("service-quotas", region_name=region)
    out = {}
    for k, (svc, code) in (("spot_vcpus", SPOT_G_QUOTA), ("ondemand_vcpus", OD_G_QUOTA)):
        out[k] = float(sq.get_service_quota(ServiceCode=svc, QuotaCode=code)["Quota"]["Value"])
    return out


def fix_secrets_access(env, sess) -> str:
    """Let the ingest role (ingest + delivery boxes) read the secrets the console stores under gamescope/* and assume
    a client's read-only footage role (the client's trust policy + external id decide whether it may)."""
    acct = sess.client("sts").get_caller_identity()["Account"]
    pol = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"],
         "Resource": f"arn:aws:secretsmanager:{env.region}:{acct}:secret:gamescope/*"},
        {"Effect": "Allow", "Action": ["kms:Decrypt"], "Resource": "*",
         "Condition": {"StringEquals": {"kms:ViaService": f"secretsmanager.{env.region}.amazonaws.com"}}},
        {"Effect": "Allow", "Action": ["sts:AssumeRole"], "Resource": "arn:aws:iam::*:role/*"}]}
    sess.client("iam").put_role_policy(RoleName=env.ingest_role, PolicyName=SECRETS_POLICY, PolicyDocument=json.dumps(pol))
    return SECRETS_POLICY


SSM_CORE = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"


def session_manager_item(env, sess) -> dict:
    iam = sess.client("iam")
    missing = []
    for role in (env.worker_role, env.ingest_role):
        try:
            arns = [p["PolicyArn"] for p in iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]]
            if SSM_CORE not in arns:
                missing.append(role)
        except ClientError:
            missing.append(role)
    if missing:
        return item("session_manager", "Box access without SSH keys (Session Manager)", "warn",
                    "not enabled on " + ", ".join(missing) + " -- then the launch template needs no key pair",
                    fix="session_manager")
    return item("session_manager", "Box access without SSH keys (Session Manager)", "ok",
                "enabled on both box roles" + (f"; the environment still names key pair {env.key_name}" if env.key_name else ""))


def fix_session_manager(env, sess) -> list[str]:
    iam = sess.client("iam")
    for role in (env.worker_role, env.ingest_role):
        iam.attach_role_policy(RoleName=role, PolicyArn=SSM_CORE)
    return [env.worker_role, env.ingest_role]
