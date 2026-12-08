"""Forward archive: free data with no downloadable history, saved daily in the data repo.

uv run python scripts/forward_archive.py --data-dir ../trading-os-data [--force]
"""

from trading_os.forward_archive import main

if __name__ == "__main__":
    raise SystemExit(main())
