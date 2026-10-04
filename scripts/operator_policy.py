"""Print the console's IAM policies (offline, no AWS).

    .venv\\Scripts\\python.exe scripts\\operator_policy.py --worker-aws <match folder>\\worker_aws.json [--out policy.json]
        the operator policy (a permission set's inline policy, or the operator role's permissions policy)
    .venv\\Scripts\\python.exe scripts\\operator_policy.py --trust-for <IAM user ARN>
        IAM user + MFA sign-in: the operator role's trust policy -- that one user, and only with MFA
    .venv\\Scripts\\python.exe scripts\\operator_policy.py --user-policy-for <operator role ARN>
        IAM user + MFA sign-in: the user's only permission -- assume that role

Use it before the console can sign you in; afterwards Settings shows the operator policy, written from the saved
environment. Role / auto scaling group names default to the ones fleet.ps1 creates.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from gsconsole.services.iam_policy import (env_from_worker_aws, operator_policy, role_trust_policy,  # noqa: E402
                                           user_policy)


def main():
    ap = argparse.ArgumentParser()
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--worker-aws", help="the operator policy, from the match folder's worker_aws.json")
    what.add_argument("--trust-for", help="the operator role's trust policy for this IAM user ARN")
    what.add_argument("--user-policy-for", help="the IAM user's policy for this operator role ARN")
    ap.add_argument("--asg", default="", help="auto scaling group (default gamescope-fleet)")
    ap.add_argument("--worker-role", default="", help="fleet box role (default gamescope-worker)")
    ap.add_argument("--ingest-role", default="", help="ingest / delivery box role (default gamescope-ingest)")
    ap.add_argument("--out", default="", help="write here instead of printing")
    a = ap.parse_args()
    try:
        if a.trust_for:
            pol = role_trust_policy(a.trust_for.strip())
        elif a.user_policy_for:
            pol = user_policy(a.user_policy_for.strip())
        else:
            w = json.loads(Path(a.worker_aws).read_text(encoding="utf-8-sig"))
            pol = operator_policy(env_from_worker_aws(w, asg_name=a.asg, worker_role=a.worker_role,
                                                      ingest_role=a.ingest_role))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    text = json.dumps(pol, indent=2)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {a.out} ({len(text)} characters)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
