"""The fleet, console side: a boto3 port of cloud/match/fleet.ps1's up / scale / down / status / ingest / deliver.

Same names, same shapes, same user-data as fleet.ps1 writes -- fleet.ps1 keeps working beside it. Every launch runs
with the signed-in operator's credentials; nothing here holds a secret.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from .. import config, cv

INGEST_TYPE, DELIVER_TYPE = "c6i.8xlarge", "c6i.8xlarge"
TYPE_VCPUS = {"g6.xlarge": 4, "g5.xlarge": 4, "g6.2xlarge": 8, "g5.2xlarge": 8, "g6.4xlarge": 16, "g5.4xlarge": 16,
              "g4dn.xlarge": 4, "g4dn.2xlarge": 8}
# Linux on-demand list prices, us-east-1 (USD/h) -- the fallback when the Pricing API is not reachable
OD_PRICE = {"g6.xlarge": 0.805, "g5.xlarge": 1.006, "g6.2xlarge": 0.978, "g5.2xlarge": 1.212, "g4dn.xlarge": 0.526,
            "g4dn.2xlarge": 0.752, "c6i.8xlarge": 1.36, "m6i.large": 0.096}
log = logging.getLogger("gsconsole.fleet")

# ── the box hold + the stop note (eve, 10 Oct) ──────────────────────────────────────────────────
# A box that FAILS is kept HOLD_MIN minutes for a look, then ends itself (shutdown = terminate). The operator's role
# never terminates an instance, so "Shut it down" leaves a STOP NOTE in the hub (<prefix>/<match>/boxes/stop-<id>);
# the box polls for it through the hold and powers off. Boxes launched with the note's poll carry STOP_TAG; MATCH_TAG
# names the match folder the box polls under.
HOLD_MIN = 45
BOX_NAMES = {"ingest": "gamescope-ingest", "deliver": "gamescope-deliver"}
STOP_TAG, MATCH_TAG = "gamescope:stop-note", "gamescope:match"


class BoxBusy(RuntimeError):
    """One ingest (or delivery) box at a time: a launch found one up. The API words it with the box's run."""

    def __init__(self, kind: str, ids: list[str]):
        self.kind, self.ids = kind, list(ids)
        super().__init__(f"{'a delivery' if kind == 'deliver' else 'an ingest'} box is already up ({', '.join(ids)}): "
                         "one at a time -- it has to end first")


def stop_key(env, match: str, iid: str) -> str:
    return f"{env.store_prefix.strip('/')}/{match}/boxes/stop-{iid}"


def after_bash(env, match: str, label: str, keep: bool) -> str:
    """The user-data's last lines: done -> power off; failed -> the hold, ended early by the console's stop note.
    An ingest box's rc 4 = its first source listing failed (a dead Drive token): the log is pushed and there is nothing
    on the box to look at, so it powers off too -- a hold would only block the next try."""
    if keep:
        return f"echo '{label} box kept running'"
    note = stop_key(env, match, "")
    off = "[ $rc -eq 0 ]" if label == "delivery" else "[ $rc -eq 0 ] || [ $rc -eq 4 ]"
    return f"""if {off}; then shutdown -h now; else
    shutdown -h +{HOLD_MIN} "{label} failed (rc $rc): box kept {HOLD_MIN} min"
    TOK=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 21600")
    IID=$(curl -s -H "X-aws-ec2-metadata-token: $TOK" http://169.254.169.254/latest/meta-data/instance-id)
    for i in $(seq 1 {HOLD_MIN * 2 + 10}); do
        if [ -n "$IID" ] && aws s3api head-object --region {env.region} --bucket {env.bucket} --key "{note}$IID" >/dev/null 2>&1; then
            shutdown -h now "{label}: the console asked to shut down"; break
        fi
        sleep 30
    done
fi"""


def fresh_log(env, sess, match: str, rel: str, iid: str, kind: str) -> str | None:
    """A new box starts on a clean log. Every box of a match writes ONE log key, and the sync reads it seconds after
    a launch while the box needs a minute or two to push its first line -- so it judged the new box by the last
    one's `EXIT` (eve's second copy). The previous log is kept beside it (<name>-<its time>.log, returned) and
    replaced by one line naming the new box."""
    s3 = sess.client("s3", region_name=env.region)
    key = f"{env.store_prefix.strip('/')}/{match}/{rel}"
    kept = None
    try:
        head = s3.head_object(Bucket=env.bucket, Key=key)
        kept = f"{key[:-4]}-{head['LastModified'].strftime('%Y%m%dT%H%M%S')}.log"
        s3.copy_object(Bucket=env.bucket, Key=kept, CopySource={"Bucket": env.bucket, "Key": key})
    except Exception:              # noqa: BLE001 -- no earlier log (the usual first launch)
        kept = None
    line = f"[{kind} {time.strftime('%H:%M:%S', time.gmtime())}] launched box {iid}: its own log replaces this line once it boots\n"
    s3.put_object(Bucket=env.bucket, Key=key, Body=line.encode())
    return kept


def _fresh_log_safe(env, sess, match: str, rel: str, iid: str, kind: str) -> str | None:
    try:                           # the box is already launched: a log hiccup must not lose its run
        return fresh_log(env, sess, match, rel, iid, kind)
    except Exception as e:         # noqa: BLE001
        log.warning("could not start a fresh log for %s %s: %s", match, rel, e)
        return None


_ROOT_GB: dict[str, int] = {}


def image_root_gb(ec2, image_id: str) -> int | None:
    """The machine image's own root volume (GB): a launch asking for less is refused by AWS ("Volume of size 100GB
    is smaller than snapshot ..., expect size >= 120GB" -- eve's first copy). None when it cannot be read."""
    if image_id in _ROOT_GB:
        return _ROOT_GB[image_id]
    try:
        img = ec2.describe_images(ImageIds=[image_id])["Images"][0]
    except Exception:              # noqa: BLE001
        return None
    for m in img.get("BlockDeviceMappings") or []:
        size = (m.get("Ebs") or {}).get("VolumeSize")
        if m.get("DeviceName") == img.get("RootDeviceName") and size:
            _ROOT_GB[image_id] = int(size)
            return _ROOT_GB[image_id]
    return None


# ── code push (fleet.ps1 Push-Code) ─────────────────────────────────────────────────────────────

def code_tar(repo: Path) -> tuple[bytes, str, int]:
    """git-tracked files + uncommitted changes, never an ignored file -> (tar bytes, key, file count)."""
    files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=repo,
                           capture_output=True, text=True, check=True).stdout.splitlines()
    files = [f for f in files if (repo / f).is_file()]
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True,
                          check=True).stdout.strip()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for f in sorted(files):
            t.add(repo / f, arcname=f)
    data = buf.getvalue()
    h = hashlib.md5(data).hexdigest()[:8]
    return data, f"code/code-{head}-{h}.tar", len(files)


def push_code(env, sess) -> dict:
    repo = config.cv_repo()
    if repo is None:
        raise RuntimeError("no CV checkout to push")
    data, key, n = code_tar(repo)
    s3 = sess.client("s3", region_name=env.region)
    try:
        s3.head_object(Bucket=env.bucket, Key=key)
        uploaded = False
    except Exception:              # noqa: BLE001
        s3.put_object(Bucket=env.bucket, Key=key, Body=data)
        uploaded = True
    s3.put_object(Bucket=env.bucket, Key="code/CURRENT", Body=key.encode())
    return {"key": key, "files": n, "mb": round(len(data) / 2 ** 20, 1), "uploaded": uploaded}


def current_code(env, sess) -> str | None:
    try:
        return sess.client("s3", region_name=env.region).get_object(Bucket=env.bucket, Key="code/CURRENT")["Body"].read().decode().strip()
    except Exception:              # noqa: BLE001
        return None


def code_fetch_bash(env) -> str:
    """fleet.ps1 CodeFetchBash, verbatim in behaviour."""
    b, r = env.bucket, env.region
    return f"""CODEKEY=$(aws s3 cp --region {r} s3://{b}/code/CURRENT - 2>/dev/null || true)
if [ -n "$CODEKEY" ]; then
    aws s3 cp --region {r} --only-show-errors "s3://{b}/$CODEKEY" /tmp/code.tar
    rm -rf /home/ubuntu/CV-perf.new && mkdir -p /home/ubuntu/CV-perf.new
    tar -xf /tmp/code.tar -C /home/ubuntu/CV-perf.new
    cp /home/ubuntu/CV-perf/*.pt /home/ubuntu/CV-perf.new/ 2>/dev/null || true
    rm -rf /home/ubuntu/CV-perf && mv /home/ubuntu/CV-perf.new /home/ubuntu/CV-perf
    echo "$CODEKEY" > /home/ubuntu/CV-perf/.code_version
    chown -R ubuntu:ubuntu /home/ubuntu/CV-perf
fi
sudo -u ubuntu -H bash -c 'P=/home/ubuntu/.venv-cv/bin; $P/pip freeze | grep -i -E "^(torch|torchvision|nvidia-|tensorrt)" > /tmp/image.pin; $P/pip install -q -c /tmp/image.pin -r /home/ubuntu/CV-perf/requirements.txt' || echo "requirements top-up failed -- the selftest decides"
"""


# ── the fleet (ASG) ─────────────────────────────────────────────────────────────────────────────

def subnets(env, sess, types: list[str]) -> tuple[str, list[str]]:
    """Default-VPC subnets in zones that sell every type (fleet.ps1 Subnets, scale-50)."""
    ec2 = sess.client("ec2", region_name=env.region)
    vpc = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"][0]["VpcId"]
    subs = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["Subnets"]
    offers = ec2.describe_instance_type_offerings(LocationType="availability-zone",
                                                  Filters=[{"Name": "instance-type", "Values": types}])["InstanceTypeOfferings"]
    by_zone: dict[str, set] = {}
    for o in offers:
        by_zone.setdefault(o["Location"], set()).add(o["InstanceType"])
    all_, any_, notes = [], [], []
    for sn in subs:
        have = by_zone.get(sn["AvailabilityZone"], set())
        if have:
            any_.append(sn["SubnetId"])
        missing = [t for t in types if t not in have]
        if not missing:
            all_.append(sn["SubnetId"])
        else:
            notes.append(f"zone {sn['AvailabilityZone']} lacks {'/'.join(missing)}")
    pick = all_ if len(all_) >= 2 else any_
    if not pick:
        raise RuntimeError(f"no default-VPC zone offers any of {'/'.join(types)}")
    return ",".join(pick), notes


def asg_state(env, sess) -> dict:
    asg = sess.client("autoscaling", region_name=env.region)
    gs = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg_name])["AutoScalingGroups"]
    if not gs:
        return {"exists": False, "desired": 0, "instances": []}
    g = gs[0]
    mip = g.get("MixedInstancesPolicy") or {}
    dist = mip.get("InstancesDistribution", {})
    ids = [i["InstanceId"] for i in g.get("Instances", [])]
    markets = {}
    if ids:
        ec2 = sess.client("ec2", region_name=env.region)
        for k in range(0, len(ids), 100):
            for res in ec2.describe_instances(InstanceIds=ids[k:k + 100]).get("Reservations", []):
                for i in res["Instances"]:
                    markets[i["InstanceId"]] = {"market": "spot" if i.get("InstanceLifecycle") == "spot" else "on-demand",
                                                "launched": i.get("LaunchTime").isoformat() if i.get("LaunchTime") else None,
                                                "state": i["State"]["Name"]}
    inst = [{"id": i["InstanceId"], "type": i.get("InstanceType"), "zone": i.get("AvailabilityZone"),
             "lifecycle": i.get("LifecycleState"), "health": i.get("HealthStatus"), **markets.get(i["InstanceId"], {})}
            for i in g.get("Instances", [])]
    return {"exists": True, "desired": g["DesiredCapacity"], "min": g["MinSize"], "max": g["MaxSize"],
            "on_demand_base": int(dist.get("OnDemandBaseCapacity", 0) or 0),
            "types": [o["InstanceType"] for o in mip.get("LaunchTemplate", {}).get("Overrides", [])],
            "instances": inst,
            "running_spot": sum(1 for i in inst if i.get("market") == "spot" and i.get("lifecycle") == "InService"),
            "running_on_demand": sum(1 for i in inst if i.get("market") == "on-demand" and i.get("lifecycle") == "InService")}


def no_rebalance(asg, env) -> str | None:
    """A box ending itself unbalances the zones, and AZRebalance then terminates a box elsewhere, busy or not (AWS: "you
    explicitly terminate ... and then the group becomes unbalanced"). Our boxes are never meant to move. Best effort:
    a role without the permission keeps the old behaviour and gets a note."""
    try:
        asg.suspend_processes(AutoScalingGroupName=env.asg_name, ScalingProcesses=["AZRebalance"])
        return None
    except Exception as e:         # noqa: BLE001
        log.warning("AZRebalance not suspended: %s", e)
        return f"zone rebalancing is still on: {str(e)[:200]}"


def fleet_up(env, sess, boxes: int, types: list[str] | None = None, on_demand_base: int | None = None,
             max_boxes: int | None = None) -> dict:
    max_boxes = max_boxes or env.max_boxes or 48
    if boxes < 1:
        raise ValueError("boxes must be at least 1")
    if boxes > max_boxes:
        raise ValueError(f"{boxes} boxes exceeds the limit of {max_boxes}")
    asg = sess.client("autoscaling", region_name=env.region)
    cur = asg_state(env, sess)
    types = types or (cur["types"] if cur["exists"] and cur["types"] else list(env.worker_types))
    base = on_demand_base if on_demand_base is not None else (cur["on_demand_base"] if cur["exists"] else 0)
    if base > boxes:
        raise ValueError(f"the on-demand floor {base} exceeds the {boxes} boxes asked for")
    mip = {"LaunchTemplate": {"LaunchTemplateSpecification": {"LaunchTemplateName": env.launch_template, "Version": "$Default"},
                              "Overrides": [{"InstanceType": t} for t in types]},
           "InstancesDistribution": {"OnDemandBaseCapacity": base, "OnDemandPercentageAboveBaseCapacity": 0,
                                     "OnDemandAllocationStrategy": "prioritized",
                                     "SpotAllocationStrategy": "price-capacity-optimized"}}
    if not cur["exists"]:
        subs, notes = subnets(env, sess, types)
        asg.create_auto_scaling_group(AutoScalingGroupName=env.asg_name, MixedInstancesPolicy=mip, MinSize=0,
                                      MaxSize=max_boxes, DesiredCapacity=boxes, VPCZoneIdentifier=subs,
                                      Tags=[{"Key": "gamescope", "Value": "worker", "PropagateAtLaunch": True}])
        note = no_rebalance(asg, env)
        return {"created": True, "desired": boxes, "types": types, "on_demand_base": base, "zones": notes,
                **({"note": note} if note else {})}
    reshaped = set(types) != set(cur["types"]) or base != cur["on_demand_base"]
    if reshaped:
        asg.update_auto_scaling_group(AutoScalingGroupName=env.asg_name, MixedInstancesPolicy=mip)
        if set(types) != set(cur["types"]):
            subs, _ = subnets(env, sess, types)
            asg.update_auto_scaling_group(AutoScalingGroupName=env.asg_name, VPCZoneIdentifier=subs)
    asg.update_auto_scaling_group(AutoScalingGroupName=env.asg_name, MaxSize=max_boxes, DesiredCapacity=boxes)
    note = no_rebalance(asg, env)
    return {"created": False, "desired": boxes, "types": types, "on_demand_base": base, "reshaped": reshaped,
            **({"note": note} if note else {})}


def fleet_scale(env, sess, boxes: int) -> dict:
    if boxes > (env.max_boxes or 48):
        raise ValueError(f"{boxes} boxes exceeds the limit of {env.max_boxes}")
    sess.client("autoscaling", region_name=env.region).update_auto_scaling_group(
        AutoScalingGroupName=env.asg_name, DesiredCapacity=boxes)
    return {"desired": boxes}


def set_on_demand_base(env, sess, base: int) -> None:
    asg = sess.client("autoscaling", region_name=env.region)
    g = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg_name])["AutoScalingGroups"][0]
    mip = g["MixedInstancesPolicy"]
    mip["InstancesDistribution"]["OnDemandBaseCapacity"] = base
    lt = mip["LaunchTemplate"]["LaunchTemplateSpecification"]
    lt.pop("LaunchTemplateId", None)
    asg.update_auto_scaling_group(AutoScalingGroupName=env.asg_name, MixedInstancesPolicy=mip)


def fleet_down(env, sess) -> dict:
    asg = sess.client("autoscaling", region_name=env.region)
    groups = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg_name])["AutoScalingGroups"]
    if not groups:
        return {"desired": 0, "note": "no fleet"}
    # a box holding a unit protects itself from scale-in (eve2s2-33); Down means now, so the protection goes first and the
    # boxes end as they always did: SIGTERM, the unit released on a fresh message
    ids, note = [i["InstanceId"] for i in groups[0].get("Instances", [])], None
    try:
        for k in range(0, len(ids), 50):
            asg.set_instance_protection(InstanceIds=ids[k:k + 50], AutoScalingGroupName=env.asg_name, ProtectedFromScaleIn=False)
    except Exception as e:         # noqa: BLE001
        log.warning("scale-in protection not cleared: %s", e)
        note = f"a box holding a unit finishes it first: {str(e)[:200]}"
    asg.update_auto_scaling_group(AutoScalingGroupName=env.asg_name, MinSize=0, DesiredCapacity=0)
    return {"desired": 0, **({"note": note} if note else {})}


# ── the dead letters (eve2s2-33): what the queues gave up on, shown and sent back ─────

def _dead_row(m: dict) -> dict:
    try:
        body = json.loads(m["Body"])
    except (TypeError, ValueError):
        body = {}
    a = m.get("Attributes") or {}
    sent = int(a["SentTimestamp"]) / 1000 if a.get("SentTimestamp") else None
    return {"id": m["MessageId"], "body": body if isinstance(body, dict) else {},
            "sent_at": dt.datetime.fromtimestamp(sent, dt.timezone.utc).isoformat(timespec="seconds") if sent else None}


def dead_letters(env, sess, rounds: int = 5) -> list[dict]:
    """A look at the dead-letter queue that takes nothing: visibility 0 leaves every message where it is. SQS samples, so a
    few rounds, keyed by id."""
    if not env.queue_dlq:
        return []
    sqs = sess.client("sqs", region_name=env.region)
    seen: dict[str, dict] = {}
    for _ in range(rounds):
        ms = sqs.receive_message(QueueUrl=env.queue_dlq, MaxNumberOfMessages=10, VisibilityTimeout=0, WaitTimeSeconds=0,
                                 AttributeNames=["All"]).get("Messages") or []
        if not ms:
            break
        for m in ms:
            seen.setdefault(m["MessageId"], _dead_row(m))
    return sorted(seen.values(), key=lambda r: r["sent_at"] or "")


def _take_dead_letter(sqs, url: str, message_id: str, rounds: int = 10) -> dict:
    """The one message, held for 30 s; every other one seen on the way goes straight back."""
    for _ in range(rounds):
        ms = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, VisibilityTimeout=30, WaitTimeSeconds=0,
                                 AttributeNames=["All"]).get("Messages") or []
        hit = None
        for m in ms:
            if m["MessageId"] == message_id:
                hit = m
            else:
                sqs.change_message_visibility(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"], VisibilityTimeout=0)
        if hit:
            return hit
        if not ms:
            break
    raise ValueError("no such dead letter: it may have been sent back already")


def resend_dead_letter(env, sess, message_id: str) -> dict:
    """Back on its own queue as a fresh message: a full budget of tries. The send comes first, so a failure in between
    leaves a copy too many, which the worker drops, never a unit with no message."""
    sqs = sess.client("sqs", region_name=env.region)
    m = _take_dead_letter(sqs, env.queue_dlq, message_id)
    body = _dead_row(m)["body"]
    if not body.get("kind") or not body.get("match"):
        sqs.change_message_visibility(QueueUrl=env.queue_dlq, ReceiptHandle=m["ReceiptHandle"], VisibilityTimeout=0)
        raise ValueError("this dead letter is not a unit: discard it")
    url = env.queue_camera if body["kind"] == "camera" else env.queue_fuse
    if not url:
        raise ValueError("the environment has no queue URL for this unit -- run the environment check")
    body.pop("lost", None)
    new_id = sqs.send_message(QueueUrl=url, MessageBody=json.dumps(body))["MessageId"]
    sqs.delete_message(QueueUrl=env.queue_dlq, ReceiptHandle=m["ReceiptHandle"])
    return {"message_id": new_id, "body": body}


def discard_dead_letter(env, sess, message_id: str) -> None:
    sqs = sess.client("sqs", region_name=env.region)
    m = _take_dead_letter(sqs, env.queue_dlq, message_id)
    sqs.delete_message(QueueUrl=env.queue_dlq, ReceiptHandle=m["ReceiptHandle"])


def queue_depths(env, sess) -> dict:
    out = {}
    for k in ("camera", "fuse", "dlq"):
        url = getattr(env, f"queue_{k}")
        if not url:
            continue
        try:
            a = sess.client("sqs", region_name=env.region).get_queue_attributes(
                QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
            out[k] = {"ready": int(a["ApproximateNumberOfMessages"]), "inflight": int(a["ApproximateNumberOfMessagesNotVisible"])}
        except Exception as e:     # noqa: BLE001
            out[k] = {"error": str(e)[:200]}
    return out


# ── capacity: quotas, prices, spot placement scores ────────────────────────────────────────────

def spot_prices(env, sess, types: list[str]) -> dict:
    ec2 = sess.client("ec2", region_name=env.region)
    r = ec2.describe_spot_price_history(InstanceTypes=types, ProductDescriptions=["Linux/UNIX"], MaxResults=300)
    best: dict[str, dict] = {}
    for p in r.get("SpotPriceHistory", []):
        t, z, price = p["InstanceType"], p["AvailabilityZone"], float(p["SpotPrice"])
        d = best.setdefault(t, {"min": price, "max": price, "zones": {}})
        if z not in d["zones"]:
            d["zones"][z] = price
        d["min"], d["max"] = min(d["min"], price), max(d["max"], price)
    for t, d in best.items():
        zs = sorted(d["zones"].values())
        d["median"] = zs[len(zs) // 2] if zs else None
    return best


def on_demand_prices(env, sess, types: list[str]) -> dict:
    out = {}
    try:
        pr = sess.client("pricing", region_name="us-east-1")
        loc = {"us-east-1": "US East (N. Virginia)", "us-east-2": "US East (Ohio)", "us-west-2": "US West (Oregon)",
               "eu-west-2": "EU (London)", "eu-west-1": "EU (Ireland)", "ap-south-1": "Asia Pacific (Mumbai)"}.get(env.region)
        for t in types:
            f = [{"Type": "TERM_MATCH", "Field": "instanceType", "Value": t},
                 {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
                 {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
                 {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
                 {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"}]
            if loc:
                f.append({"Type": "TERM_MATCH", "Field": "location", "Value": loc})
            items = pr.get_products(ServiceCode="AmazonEC2", Filters=f, MaxResults=5)["PriceList"]
            for it in items:
                j = json.loads(it)
                for term in j.get("terms", {}).get("OnDemand", {}).values():
                    for dim in term.get("priceDimensions", {}).values():
                        usd = float(dim["pricePerUnit"].get("USD", 0))
                        if usd > 0:
                            out[t] = usd
                if t in out:
                    break
    except Exception:              # noqa: BLE001 -- the list-price table stands in
        pass
    for t in types:
        out.setdefault(t, OD_PRICE.get(t))
    return out


def placement_scores(env, sess, types: list[str], target: int) -> dict:
    """AWS's 1-10 likelihood that a spot request of `target` boxes succeeds, per zone."""
    try:
        ec2 = sess.client("ec2", region_name=env.region)
        r = ec2.get_spot_placement_scores(InstanceTypes=types, TargetCapacity=max(1, target),
                                          TargetCapacityUnitType="units", SingleAvailabilityZone=True,
                                          RegionNames=[env.region])
        return {"zones": {x.get("AvailabilityZoneId", x.get("Region")): x["Score"] for x in r.get("SpotPlacementScores", [])}}
    except Exception as e:         # noqa: BLE001
        return {"error": str(e)[:200]}


# ── ingest + delivery boxes (fleet.ps1 -Action ingest / deliver) ───────────────────────────────

def _sg_id(env, sess) -> str:
    if env.security_group and env.security_group.startswith("sg-"):
        return env.security_group
    ec2 = sess.client("ec2", region_name=env.region)
    gs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [env.security_group or "gamescope-ssh"]}])["SecurityGroups"]
    if not gs:
        raise RuntimeError("the fleet's security group was not found -- run the environment check")
    return gs[0]["GroupId"]


def _running(env, sess, name: str) -> list[str]:
    ec2 = sess.client("ec2", region_name=env.region)
    r = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": [name]},
                                        {"Name": "instance-state-name", "Values": ["pending", "running"]}])
    return [i["InstanceId"] for res in r["Reservations"] for i in res["Instances"]]


def make_bundle(rig_dir: Path) -> tuple[Path, str]:
    """match_worker.make_rig_bundle over an uploaded calibration folder (rig.json + calib/)."""
    mw = cv.mod("match_worker")
    out = Path(tempfile.mkdtemp(prefix="gsbundle_"))
    tar, digest = mw.make_rig_bundle(rig_dir / "rig.json", out)
    return Path(tar), digest


def launch_ingest(env, sess, match: str, match_config: dict, bundle: tuple[Path, str], *, plan_only=False,
                  videos=True, itype=INGEST_TYPE, vol_gb=500, keep=False, push=True) -> dict:
    busy = _running(env, sess, BOX_NAMES["ingest"])
    if busy:
        raise BoxBusy("ingest", busy)
    if not env.queue_camera or not env.queue_fuse:
        raise RuntimeError("the queues are not set -- run the environment check")
    tar, digest = bundle
    rig_key = f"{match}/rig/rig-{digest}.tar"
    mc = dict(match_config)
    mc["match"] = match
    mc["rig_bundle"] = {"key": rig_key, "hash": digest}
    if plan_only:
        mc["plan_only"] = True
    for k in ("cams", "lock", "marks"):
        if not mc.get(k):
            raise ValueError(f"the match config lacks {k!r}")
    s3 = sess.client("s3", region_name=env.region)
    pre = env.store_prefix.strip("/")
    s3.upload_file(str(tar), env.bucket, f"{pre}/{rig_key}")
    s3.put_object(Bucket=env.bucket, Key=f"{pre}/{match}/ingest/match.json", Body=json.dumps(mc, indent=2).encode())
    code = push_code(env, sess) if push else {"key": current_code(env, sess)}
    after = after_bash(env, match, "ingest", keep)
    ud = f"""#!/bin/bash
{code_fetch_bash(env)}
sudo -u ubuntu -H bash /home/ubuntu/CV-perf/cloud/match/ingest_box.sh {match} {env.bucket} {env.region} {env.queue_camera} {env.queue_fuse} {"videos" if videos else "novideos"}; rc=$?
{after}
"""
    iid = _run_instance(env, sess, itype, vol_gb, 600, ud, BOX_NAMES["ingest"], "ingest", match)
    kept = _fresh_log_safe(env, sess, match, "ingest/ingest.log", iid, "ingest")
    return {"instance_id": iid, "rig_key": rig_key, "code": code, "match_config": mc, "previous_log": kept}


def launch_box_mode(env, sess, match: str, match_config: dict, *, itype="c6i.4xlarge", vol_gb=200, keep=False,
                    push=True) -> dict:
    """An ingest box in a console mode that needs no rig bundle: `copy` (originals -> S3), `sample` (the
    calibration sample) or `prep` (8 + 8b + 9c of that sample on the uploaded outlines -- a GPU type). match_config
    ['mode'] names it; cloud/match/ingest_box.sh branches on it."""
    if match_config.get("mode") not in ("copy", "sample", "prep"):
        raise ValueError("launch_box_mode runs copy, sample or prep")
    busy = _running(env, sess, BOX_NAMES["ingest"])
    if busy:
        raise BoxBusy("ingest", busy)
    s3 = sess.client("s3", region_name=env.region)
    pre = env.store_prefix.strip("/")
    s3.put_object(Bucket=env.bucket, Key=f"{pre}/{match}/ingest/match.json", Body=json.dumps(match_config, indent=2).encode())
    code = push_code(env, sess) if push else {"key": current_code(env, sess)}
    after = after_bash(env, match, match_config["mode"], keep)
    ud = f"""#!/bin/bash
{code_fetch_bash(env)}
sudo -u ubuntu -H bash /home/ubuntu/CV-perf/cloud/match/ingest_box.sh {match} {env.bucket} {env.region} {env.queue_camera or '-'} {env.queue_fuse or '-'} novideos; rc=$?
{after}
"""
    iid = _run_instance(env, sess, itype, vol_gb, 600, ud, BOX_NAMES["ingest"], "ingest", match)
    kept = _fresh_log_safe(env, sess, match, "ingest/ingest.log", iid, "ingest")
    return {"instance_id": iid, "code": code, "previous_log": kept}


def launch_deliver(env, sess, match: str, *, mode="upload", fixture: str | None = None, halves: str | None = None,
                   itype="m6i.large", vol_gb=400, jobs=8, threads=4, keep=False, push=True) -> dict:
    busy = _running(env, sess, BOX_NAMES["deliver"])
    if busy:
        raise BoxBusy("deliver", busy)
    s3 = sess.client("s3", region_name=env.region)
    pre = env.store_prefix.strip("/")
    for k in ("plan.json", "delivery/delivery.json"):              # a cut game has the one, a phones match the other
        try:
            s3.head_object(Bucket=env.bucket, Key=f"{pre}/{match}/{k}")
            break
        except Exception as e:     # noqa: BLE001
            no = e
    else:
        raise RuntimeError(f"{match}/plan.json is not in the hub -- the game was never cut") from no
    code = push_code(env, sess) if push else {"key": current_code(env, sess)}
    after = after_bash(env, match, "delivery", keep)
    ud = f"""#!/bin/bash
{code_fetch_bash(env)}
sudo -u ubuntu -H bash /home/ubuntu/CV-perf/cloud/match/deliver_box.sh {match} {env.bucket} {env.region} {mode} {fixture or "-"} {jobs} {threads} {halves or "-"}; rc=$?
{after}
"""
    iid = _run_instance(env, sess, itype, vol_gb, 500, ud, BOX_NAMES["deliver"], "deliver", match)
    kept = _fresh_log_safe(env, sess, match, "delivery/deliver.log", iid, "deliver")
    return {"instance_id": iid, "code": code, "previous_log": kept}


def _run_instance(env, sess, itype: str, vol_gb: int, throughput: int, user_data: str, name: str, role_tag: str,
                  match: str = "", profile: str | None = None, market: dict | None = None,
                  subnet: str | None = None) -> str:
    """profile: the instance profile (default the ingest role; an edge box takes the worker role); market: spot
    options (default on-demand); subnet: the default-VPC subnet, i.e. the zone (default: EC2 picks)"""
    if not env.image_id:
        raise RuntimeError("no machine image set -- run the environment check")
    ec2 = sess.client("ec2", region_name=env.region)
    vol_gb = max(int(vol_gb), image_root_gb(ec2, env.image_id) or 0)     # never smaller than the image's own root
    tags = [{"Key": "Name", "Value": name}, {"Key": "gamescope", "Value": role_tag}, {"Key": STOP_TAG, "Value": "1"}]
    if match:
        tags.append({"Key": MATCH_TAG, "Value": match})
    kw = dict(ImageId=env.image_id, InstanceType=itype, MinCount=1, MaxCount=1,
              SecurityGroupIds=[_sg_id(env, sess)], IamInstanceProfile={"Name": profile or env.ingest_role},
              BlockDeviceMappings=[{"DeviceName": "/dev/sda1", "Ebs": {"VolumeSize": vol_gb, "VolumeType": "gp3",
                                                                      "Throughput": throughput, "Iops": 6000,
                                                                      "DeleteOnTermination": True}}],
              InstanceInitiatedShutdownBehavior="terminate",
              MetadataOptions={"HttpTokens": "required", "HttpEndpoint": "enabled"},
              UserData=user_data.replace("\r\n", "\n"),        # botocore base64-encodes RunInstances user data itself
              TagSpecifications=[{"ResourceType": "instance", "Tags": tags}])
    if env.key_name:
        kw["KeyName"] = env.key_name
    if market:
        kw["InstanceMarketOptions"] = market
    if subnet:
        kw["SubnetId"] = subnet
    r = ec2.run_instances(**kw)
    return r["Instances"][0]["InstanceId"]
