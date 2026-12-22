"""Paper bars: 5-minute QQQ and MNQ bars for the paper test, saved weekly in the data repo.

uv run python scripts/paper_bars.py --data-dir ../trading-os-data
"""

from trading_os.paper_bars import main

if __name__ == "__main__":
    raise SystemExit(main())
