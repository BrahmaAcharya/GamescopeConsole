"""Run the console on this machine without a container (development).

    .venv\\Scripts\\python.exe scripts\\dev_server.py [--db <url>] [--schema <name>] [--port 8080] [--dev-signin] [--no-sync]

--db defaults to CONSOLE_DATABASE_URL (or the first-launch screen asks); --schema to CONSOLE_DB_SCHEMA (empty = public). --dev-signin enables a sign-in with no AWS
credentials to look at the screens (never on a deployed console). The built front end (frontend/dist) is served
when present; for front-end work run `npm run dev` in frontend/ as well (it proxies /api here).
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="")
    ap.add_argument("--schema", default="", help="the Postgres schema for the console's tables (default public)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--dev-signin", action="store_true")
    ap.add_argument("--no-sync", action="store_true")
    a = ap.parse_args()
    if a.db:
        os.environ["CONSOLE_DATABASE_URL"] = a.db
    if a.schema:
        os.environ["CONSOLE_DB_SCHEMA"] = a.schema
    if a.data_dir:
        os.environ["CONSOLE_DATA_DIR"] = a.data_dir
    if a.dev_signin:
        os.environ["CONSOLE_DEV_SIGNIN"] = "1"
    import uvicorn
    from gsconsole.main import create_app
    uvicorn.run(create_app(no_sync=a.no_sync), host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
