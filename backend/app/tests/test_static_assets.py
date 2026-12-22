from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.static_assets import hashed_assets


def test_assets_are_compressed_and_cached_for_good_but_a_miss_is_not(tmp_path):
    script = "console.log('waveform');\n" * 500
    (tmp_path / "index-abc.js").write_text(script, newline="")
    (tmp_path / "tiny-abc.js").write_text("1;", newline="")
    app = FastAPI()
    app.mount("/assets", hashed_assets(tmp_path))
    client = TestClient(app)

    big = client.get("/assets/index-abc.js", headers={"Accept-Encoding": "gzip"})
    assert big.text == script
    assert big.headers["content-encoding"] == "gzip"
    assert int(big.headers["content-length"]) < len(script) / 10
    assert "immutable" in big.headers["cache-control"]
    assert "javascript" in big.headers["content-type"]

    plain = client.get("/assets/index-abc.js", headers={"Accept-Encoding": "identity"})
    assert plain.text == script and "content-encoding" not in plain.headers
    assert "content-encoding" not in client.get("/assets/tiny-abc.js").headers

    # After a rebuild an old name is gone: that answer must not stick.
    missing = client.get("/assets/index-old.js")
    assert missing.status_code == 404
    assert "cache-control" not in missing.headers
