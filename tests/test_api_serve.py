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
