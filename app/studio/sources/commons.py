"""Wikimedia Commons: license-aware search and download of reusable video and music (owner decision D4).

Only Creative Commons / public-domain files are accepted. Each file keeps its title, author, licence and page URL,
and credits are produced for the end card and the published copy. Commons API etiquette: a descriptive User-Agent,
one request at a time, transcoded derivatives (smaller) instead of the original upload."""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

API = "https://commons.wikimedia.org/w/api.php"
UA = "VideoStudio/0.3 (local desktop video editor; https://github.com/dheer629/video-ai)"
OK_LICENSE = re.compile(r"^(cc0|public domain|pd\b|pd-|cc[ -]by(?:[ -]sa)?[ -]?\d(?:\.\d)?)", re.I)


def _get(url: str, timeout: float = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _text(v: Any) -> str:
    s = (v or {}).get("value", "") if isinstance(v, dict) else str(v or "")
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def license_of(meta: Dict[str, Any]) -> Dict[str, Any]:
    lic = _text(meta.get("LicenseShortName"))
    return {"license": lic, "license_url": _text(meta.get("LicenseUrl")), "author": _text(meta.get("Artist"))[:120] or "unknown",
            "share_alike": "sa" in lic.lower(), "ok": bool(OK_LICENSE.match(lic)) and "nc" not in lic.lower()
            and "nd" not in lic.lower().replace("and", "")}


def search(query: str, kind: str = "video", limit: int = 15, api: str = API, min_s: float = 6.0, max_s: float = 600.0,
           max_mb: float = 80.0) -> List[Dict[str, Any]]:
    """Reusable files matching the query, best first (higher resolution, then size)."""
    params = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": "6",
              "gsrsearch": "filetype:%s %s" % ("video" if kind == "video" else "audio", query), "gsrlimit": str(limit),
              "prop": "videoinfo", "viprop": "url|size|mime|extmetadata|derivatives|mediatype"}
    d = json.loads(_get(api + "?" + urllib.parse.urlencode(params)))
    out = []
    for pg in (d.get("query") or {}).get("pages", {}).values():
        vi = (pg.get("videoinfo") or [{}])[0]
        meta = vi.get("extmetadata") or {}
        lic = license_of(meta)
        if not lic["ok"]:
            continue
        dur = float(vi.get("duration") or 0)
        if dur and not (min_s <= dur <= max_s):
            continue
        url, size = vi.get("url", ""), vi.get("size", 0)
        if kind == "video":
            ders = [x for x in vi.get("derivatives") or [] if x.get("type", "").startswith("video/") and
                    (x.get("height") or 0) >= 480]
            ders.sort(key=lambda x: (abs((x.get("height") or 0) - 1080), x.get("height") or 0))
            if ders:
                url = ders[0]["src"]
                size = 0
        if size and size > max_mb * 1e6:
            continue
        out.append({"title": pg.get("title", "").replace("File:", ""), "url": url, "page": vi.get("descriptionurl", ""),
                    "width": vi.get("width"), "height": vi.get("height"), "duration": dur, **lic})
    out.sort(key=lambda x: (-(x.get("height") or 0), x["title"]))
    return out


def download(item: Dict[str, Any], folder: str, max_mb: float = 120.0) -> str:
    os.makedirs(folder, exist_ok=True)
    ext = os.path.splitext(urllib.parse.urlparse(item["url"]).path)[1] or ".webm"
    name = re.sub(r"[^\w\-. ]+", "_", item["title"])[:80]
    path = os.path.join(folder, os.path.splitext(name)[0] + ext)
    if not os.path.exists(path):
        req = urllib.request.Request(item["url"], headers={"User-Agent": UA})
        tmp = path + ".partial"
        n = 0
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                n += len(b)
                if n > max_mb * 1e6:
                    raise IOError("file larger than %d MB" % max_mb)
                f.write(b)
        os.replace(tmp, path)
        time.sleep(0.5)                                   # be gentle with the servers
    with open(path + ".credit.json", "w", encoding="utf-8") as f:
        json.dump(item, f, ensure_ascii=False, indent=1)
    return path


def credit_line(item: Dict[str, Any]) -> str:
    return "%s — %s (%s)" % (item["title"].rsplit(".", 1)[0][:50], item["author"][:40], item["license"])
