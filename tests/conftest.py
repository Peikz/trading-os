"""Shared test setup."""

import pytest

from trading_os import board_data, tv


@pytest.fixture(autouse=True)
def _no_live_candle(monkeypatch):
    """Tests never ask TradingView for today's candle (board_data.with_today); the tests of
    that function pass their own session and fetch."""
    monkeypatch.setattr(board_data, "_session_today", lambda now=None: None)
    board_data._today_cache.clear()


@pytest.fixture(autouse=True)
def _no_telegram(monkeypatch):
    """Tests never reach the real Telegram bot: its env vars are unset unless a test sets
    them (and then mocks requests.post)."""
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)


@pytest.fixture(autouse=True)
def _no_nyse_count(monkeypatch):
    """Tests never ask TradingView how many NYSE issues rose; the Zweig note is left out."""

    def off(rising):
        raise ConnectionError

    monkeypatch.setattr(tv, "count_nyse", off)
