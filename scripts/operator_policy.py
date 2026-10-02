"""Print the GamescopeOperator permission set's inline policy, from the fleet's worker_aws.json (offline, no AWS).

    .venv\\Scripts\\python.exe scripts\\operator_policy.py --worker-aws <match folder>\\worker_aws.json [--out policy.json]

Use it before the console can sign you in (setting up Identity Center); afterwards Settings shows the same policy,
written from the saved environment. Role / auto scaling group names default to the ones fleet.ps1 creates.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from gsconsole.services.iam_policy import env_from_worker_aws, operator_policy  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker-aws", required=True, help="the match folder's worker_aws.json")
    ap.add_argument("--asg", default="", help="auto scaling group (default gamescope-fleet)")
    ap.add_argument("--worker-role", default="", help="fleet box role (default gamescope-worker)")
    ap.add_argument("--ingest-role", default="", help="ingest / delivery box role (default gamescope-ingest)")
    ap.add_argument("--out", default="", help="write here instead of printing")
    a = ap.parse_args()
    w = json.loads(Path(a.worker_aws).read_text(encoding="utf-8-sig"))
    env = env_from_worker_aws(w, asg_name=a.asg, worker_role=a.worker_role, ingest_role=a.ingest_role)
    text = json.dumps(operator_policy(env), indent=2)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {a.out} ({len(text)} characters; Identity Center allows 32,768 for an inline policy)")
    else:
        print(text)


if __name__ == "__main__":
    main()
