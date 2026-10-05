"""Group games made before runs existed under one game (offline, against the console's database, no AWS).

    .venv\\Scripts\\python.exe scripts\\group_games.py --name "Cobham 19 Sep" --slug cob19 --kind full `
        --run c19:full --run smp:sample --run smk:sample --run smk2:sample --ok smp [--write]

Dry run by default. See backend/gsconsole/group.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from gsconsole.group import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
