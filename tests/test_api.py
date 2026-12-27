"""/v1/saves over a real server: ETag, 304 and gzip (api.py).

Runs under pytest or on its own: `python tests/test_api.py`.
"""

import contextlib
import gzip
import json
import os
import pathlib
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import api  # noqa: E402
import appdb  # noqa: E402

PATHS = ("ROOT", "DB", "CLIPS", "INBOX", "MAKING")


@contextlib.contextmanager
def _server(tmp: pathlib.Path):
    """The real handler on a free port, over an empty store in `tmp`."""
    old = {n: getattr(appdb, n) for n in PATHS}
    token = os.environ.get("APP_TOKEN")
    for n, name in zip(PATHS, ("", "app.db", "clips", "inbox", "making"), strict=True):
        setattr(appdb, n, tmp / name)
    os.environ["APP_TOKEN"] = "dummy"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(**headers):
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/v1/saves",
                                     headers={"Authorization": "Bearer dummy"} | headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:  # urllib calls a 304 an error
            return e.code, e.headers, e.read()

    try:
        yield get
    finally:
        srv.shutdown()
        srv.server_close()
        for n, v in old.items():
            setattr(appdb, n, v)
        os.environ.pop("APP_TOKEN") if token is None else os.environ.__setitem__("APP_TOKEN", token)


def _save(n: int) -> None:
    appdb.upsert(f"https://www.instagram.com/reel/{n}/", "Move", f"Растяжка {n}")


def test_unchanged_saves_are_a_bodyless_304(tmp_path):
    with _server(tmp_path) as get:
        _save(1)
        code, head, body = get()
        tag = head["ETag"]
        assert code == 200 and tag.startswith('"') and head["Cache-Control"] == "no-cache"
        assert len(json.loads(body)["saves"]) == 1

        for sent in (tag, f'"other", W/{tag}'):
            code, head, body = get(**{"If-None-Match": sent})
            assert (code, body, head["ETag"]) == (304, b"", tag)


def test_changed_saves_get_a_new_etag(tmp_path):
    with _server(tmp_path) as get:
        _save(1)
        tag = get()[1]["ETag"]
        _save(2)
        code, head, body = get(**{"If-None-Match": tag})
        assert code == 200 and head["ETag"] != tag
        assert len(json.loads(body)["saves"]) == 2


def test_gzip_only_when_asked(tmp_path):
    with _server(tmp_path) as get:
        _save(1)
        _, head, plain = get()
        assert head["Content-Encoding"] is None and int(head["Content-Length"]) == len(plain)
        code, head, packed = get(**{"Accept-Encoding": "gzip, deflate, br"})
        assert code == 200 and head["Content-Encoding"] == "gzip" and head["Vary"] == "Accept-Encoding"
        assert int(head["Content-Length"]) == len(packed)
        assert gzip.decompress(packed) == plain


if __name__ == "__main__":
    fns = [v for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)]
    for fn in fns:
        with tempfile.TemporaryDirectory() as d:
            fn(pathlib.Path(d))
        print("ok", fn.__name__)
    print(f"{len(fns)} passed")
