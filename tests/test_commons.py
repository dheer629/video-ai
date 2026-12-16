"""Wikimedia Commons source against a local HTTP fixture (no network): licence filter, derivatives, download."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from studio.sources import commons


def _meta(lic, artist="Jane Doe"):
    return {"LicenseShortName": {"value": lic}, "Artist": {"value": "<a href='x'>%s</a>" % artist},
            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0"}}


def test_search_filters_licences_and_downloads(tmp_path):
    body = b"\x1aE\xdf\xa3" + b"0" * 5000
    pages = {
        "1": {"title": "File:Waterfall 4K.webm", "videoinfo": [{"url": "{U}/orig/w.webm", "size": 900_000_000, "width": 3840,
              "height": 2160, "duration": 30, "descriptionurl": "https://commons.example/File:W", "extmetadata": _meta("CC BY 4.0"),
              "derivatives": [{"src": "{U}/t/w.720p.webm", "type": "video/webm", "height": 720},
                              {"src": "{U}/t/w.1080p.webm", "type": "video/webm", "height": 1080}]}]},
        "2": {"title": "File:Forest.webm", "videoinfo": [{"url": "{U}/f.webm", "size": 1000, "height": 1080, "duration": 20,
              "extmetadata": _meta("CC BY-NC 4.0"), "derivatives": []}]},
        "3": {"title": "File:River.ogv", "videoinfo": [{"url": "{U}/r.ogv", "size": 1000, "height": 720, "duration": 12,
              "extmetadata": _meta("CC BY-SA 3.0"), "derivatives": []}]},
        "4": {"title": "File:Old film.webm", "videoinfo": [{"url": "{U}/o.webm", "size": 1000, "height": 480, "duration": 40,
              "extmetadata": _meta("Public domain"), "derivatives": []}]},
        "5": {"title": "File:Clip ND.webm", "videoinfo": [{"url": "{U}/n.webm", "size": 1000, "height": 1080, "duration": 9,
              "extmetadata": _meta("CC BY-ND 4.0"), "derivatives": []}]},
    }

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = "http://127.0.0.1:%d" % srv.server_address[1]
            if self.path.startswith("/w/api.php"):
                assert "VideoStudio" in self.headers.get("User-Agent", "")
                b = json.dumps({"query": {"pages": json.loads(json.dumps(pages).replace("{U}", u))}}).encode()
            else:
                b = body
            self.send_response(200)
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        res = commons.search("waterfall", api="http://127.0.0.1:%d/w/api.php" % srv.server_address[1])
        titles = [r["title"] for r in res]
        assert "Forest.webm" not in titles and "Clip ND.webm" not in titles          # NC / ND rejected
        assert titles[0] == "Waterfall 4K.webm" and res[0]["url"].endswith("w.1080p.webm")   # derivative, not 900 MB
        sa = [r for r in res if r["title"] == "River.ogv"][0]
        assert sa["share_alike"] and sa["author"] == "Jane Doe"
        assert any(r["license"] == "Public domain" for r in res)
        p = commons.download(res[0], str(tmp_path))
        assert os.path.getsize(p) == len(body) and os.path.exists(p + ".credit.json")
        assert "CC BY 4.0" in commons.credit_line(res[0])
    finally:
        srv.shutdown()
