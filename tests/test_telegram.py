"""Telegram, the second push channel (Emil, 14 Dec 2026). No real HTTP calls: requests.post
is replaced by a fake that records what it was given."""

import pytest
import requests

from tests.test_notify import CTX, hits, load_config
from trading_os import notify

TOKEN, CHAT = "123:fake-token", "4242"


class Response:
    def __init__(self, code, body=None):
        self.status_code = code
        self._body = body or {}

    def json(self):
        return self._body


@pytest.fixture()
def telegram(monkeypatch):
    """The Telegram env vars set and a fake sender; `answers` are the HTTP codes in turn."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    calls, answers = [], []

    def post(url, json=None, timeout=None):
        if "api.telegram.org" not in url:
            raise AssertionError("only Telegram is faked here")
        calls.append((url, json))
        return answers.pop(0) if answers else Response(200, {"ok": True})

    monkeypatch.setattr(notify.requests, "post", post)
    return calls, answers


def test_sends_plain_text_with_the_link_last_and_no_preview(telegram, capsys):
    calls, _ = telegram
    message = notify.Message("Title", "line 1\n<b>&", click="https://example.com/r")
    assert notify.push_telegram(message) is True
    [(url, payload)] = calls
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert payload["chat_id"] == CHAT
    assert payload["text"] == "Title\n\nline 1\n<b>&\n\nhttps://example.com/r"
    assert "parse_mode" not in payload  # plain text: nothing needs escaping
    assert payload["link_preview_options"] == {"is_disabled": True}
    out = capsys.readouterr().out
    assert out == f"Telegram: sent ({len(payload['text'])} chars)\n"
    assert TOKEN not in out and CHAT not in out and "line 1" not in out


def test_missing_env_var_logs_not_set_up(monkeypatch, capsys):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)  # the chat id is missing

    def post(*args, **kwargs):
        raise AssertionError("no call without both vars")

    monkeypatch.setattr(notify.requests, "post", post)
    assert notify.push_telegram(notify.Message("T", "b")) is False
    assert capsys.readouterr().out == "Telegram: not set up\n"


def test_http_error_logs_the_code_only(telegram, capsys):
    _, answers = telegram
    answers.append(Response(400, {"description": "Bad Request: chat not found"}))
    assert notify.push_telegram(notify.Message("T", "b")) is False
    assert capsys.readouterr().out == "Telegram: failed (400)\n"


def test_network_error_never_prints_the_url(monkeypatch, capsys):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)

    def post(url, **kwargs):
        raise requests.ConnectionError(f"cannot reach {url}")

    monkeypatch.setattr(notify.requests, "post", post)
    assert notify.push_telegram(notify.Message("T", "b")) is False
    out = capsys.readouterr().out
    assert out == "Telegram: failed (ConnectionError)\n"
    assert TOKEN not in out


def test_429_waits_retry_after_and_tries_once_more(telegram, capsys):
    calls, answers = telegram
    answers += [Response(429, {"parameters": {"retry_after": 7}}), Response(200)]
    waits = []
    assert notify.push_telegram(notify.Message("T", "b"), sleep=waits.append) is True
    assert waits == [7.0] and len(calls) == 2
    assert capsys.readouterr().out.splitlines()[-1] == "Telegram: sent (4 chars)"


def test_429_twice_gives_up_after_one_retry(telegram, capsys):
    calls, answers = telegram
    answers += [Response(429, {"parameters": {"retry_after": 1}})] * 3
    assert notify.push_telegram(notify.Message("T", "b"), sleep=lambda s: None) is False
    assert len(calls) == 2  # never a loop
    assert capsys.readouterr().out.splitlines()[-1] == "Telegram: failed (429)"


def test_429_with_a_long_wait_is_not_waited_for(telegram):
    calls, answers = telegram
    answers.append(Response(429, {"parameters": {"retry_after": 3600}}))
    waits = []
    assert notify.push_telegram(notify.Message("T", "b"), sleep=waits.append) is False
    assert waits == [] and len(calls) == 1


def test_telegram_gets_the_larger_budget(telegram):
    cfg = load_config()
    results = {"ep_day": hits(n_alert=60)}
    msg = notify.build_message(CTX, results, results, cfg, click="https://example.com/r")
    # ntfy keeps its Apple budget and cuts; Telegram's 3,800 characters hold every stock.
    assert notify.payload_size(msg.title, msg.body, msg.click) <= notify.PAYLOAD_LIMIT
    assert "more on Today" in msg.body
    assert "more on Today" not in msg.telegram_body
    assert "T59" in msg.telegram_body and "T59" not in msg.body
    text = notify.telegram_text(msg)
    assert notify.telegram_size(text) <= notify.TELEGRAM_LIMIT
    assert text.endswith("\n\nhttps://example.com/r")


def test_telegram_budget_still_cuts_a_huge_push(telegram):
    cfg = load_config()
    results = {"ep_day": hits(n_alert=400)}
    msg = notify.build_message(CTX, results, results, cfg)
    assert "more on Today" in msg.telegram_body
    assert notify.telegram_size(notify.telegram_text(msg)) <= notify.TELEGRAM_LIMIT


def test_a_long_plain_message_is_cut_under_the_api_cap():
    msg = notify.Message("T", "x" * 5000, click="https://example.com")
    text = notify.telegram_text(msg)
    assert notify.telegram_size(text) <= notify.TELEGRAM_MAX
    assert text.endswith("…\n\nhttps://example.com")


def test_ntfy_failing_leaves_telegram_sent(telegram, monkeypatch, capsys):
    calls, _ = telegram

    def ntfy_down(server, topic, message):
        raise requests.ConnectionError("ntfy down")

    monkeypatch.setattr(notify, "send", ntfy_down)
    assert notify.push_all("https://ntfy.sh", "topic", notify.Message("T", "b")) is True
    assert len(calls) == 1
    assert capsys.readouterr().out.splitlines() == [
        "Push: FAILED (ConnectionError)",
        "Telegram: sent (4 chars)",
    ]


def test_telegram_failing_leaves_ntfy_sent(telegram, monkeypatch, capsys):
    _, answers = telegram
    answers.append(Response(500))
    sent = []
    monkeypatch.setattr(notify, "send", lambda server, topic, message: sent.append(message))
    assert notify.push_all("https://ntfy.sh", "topic", notify.Message("T", "b")) is True
    assert len(sent) == 1
    assert capsys.readouterr().out.splitlines() == ["Push: sent", "Telegram: failed (500)"]
