"""Load games processed before the console existed (c19, the sample, the smokes) into the console's database.

Offline: reads the match folder only -- no AWS, no network. Run it from the Console repo with its venv:

    .venv\Scripts\python.exe scripts\backfill_processed.py --db "postgresql://user:pass@host:5432/gamescope" ^
        --folder D:\Gamescope\Cobham-19-Sep ^
        --fixture c19:h1=e31cd761-ba8f-4bff-a750-f5ea8cb36ba2 --fixture c19:h2=bf5ea58c-b6bb-46e3-8098-1635433daabe

Optional --receipts <folder> with receipts_<fixture>.json files fetched from the hub marks each upload confirmed.
Re-running replaces the imported rows of those games; games created in the console are never touched.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from gsconsole.backfill import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
