"""`api.serve`: the built app beside the API, small over the wire and kept by the browser."""

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from api import serve


@pytest.fixture
def client(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>app</p>")
    (dist / "assets" / "index-abc.js").write_text("let a = 1;\n" * 1000)
    (tmp_path / "data").mkdir()
    return TestClient(serve.make_app(tmp_path, dist))


def test_the_app_is_asked_for_each_time_and_its_files_are_kept(client):
    assert client.get("/").headers["cache-control"] == "no-cache"
    js = client.get("/assets/index-abc.js")
    assert "immutable" in js.headers["cache-control"]
    assert js.headers["content-encoding"] == "gzip"
    assert js.text.startswith("let a = 1;")


def test_warming_up_never_fails_without_a_server():
    serve.warm(9, wait_s=0.1)  # nothing listens there


def test_every_letters_price_file_is_loaded_ahead(tmp_path, monkeypatch):
    from trading_os import board_data, remote_data

    names = [
        "bars_2y_2026-01-05_A.parquet",
        "bars_2y_2026-01-06_A.parquet",
        "bars_2y_2026-01-06_T.parquet",
        "bars_2y_2026-01-06__.parquet",
    ]
    monkeypatch.setattr(remote_data, "repo_of", lambda data: "me/data")
    monkeypatch.setattr(remote_data, "names", lambda repo, tag, pattern: names)
    asked = []
    monkeypatch.setattr(board_data, "bars_file", lambda data, ticker: asked.append(ticker))
    assert serve.load_prices(tmp_path) == 3
    assert asked == ["A", "T", "_"]


def test_the_app_can_be_installed(tmp_path):
    """The manifest has its own type (Windows does not know it), and the browser asks for it and
    for the service worker each time."""
    (tmp_path / "data").mkdir()
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<p>app</p>")
    (dist / "manifest.webmanifest").write_text("{}")
    (dist / "sw.js").write_text("// worker")
    client = TestClient(serve.make_app(tmp_path, dist))
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
