"""Brands, projects and assets. Originals are REFERENCED by default (never copied, edited or deleted); Copy into
project and Collect project are explicit. Each asset records identity, size, streams and a content hash, so moved or
changed files are detected and can be relinked."""
from __future__ import annotations

import json
import os
import shutil
import time
from typing import Any, Dict, List, Optional

from . import media
from .db import DB


class Library:
    def __init__(self, db: DB, cache_dir: str):
        self.db = db
        self.cache = cache_dir
        os.makedirs(cache_dir, exist_ok=True)

    # ---------------------------------------------------------------------------- brands / projects
    def brand(self, name: str, data: Optional[Dict[str, Any]] = None) -> int:
        r = self.db.one("SELECT id FROM brands WHERE name=?", (name,))
        if r:
            if data is not None:
                self.db.x("UPDATE brands SET data=? WHERE id=?", (json.dumps(data), r["id"]))
            return r["id"]
        return self.db.x("INSERT INTO brands(name,data,created) VALUES(?,?,?)", (name, json.dumps(data or {}), time.time()))

    def brand_data(self, bid: int) -> Dict[str, Any]:
        r = self.db.one("SELECT data FROM brands WHERE id=?", (bid,))
        return json.loads(r["data"]) if r else {}

    def project(self, name: str, kind: str, brand_id: Optional[int] = None, facts: Optional[Dict[str, Any]] = None) -> int:
        now = time.time()
        return self.db.x("INSERT INTO projects(brand_id,name,kind,facts,created,updated) VALUES(?,?,?,?,?,?)",
                         (brand_id, name, kind, json.dumps(facts or {}), now, now))

    def projects(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.q("SELECT * FROM projects ORDER BY updated DESC")]

    def facts(self, pid: int) -> Dict[str, Any]:
        return json.loads(self.db.one("SELECT facts FROM projects WHERE id=?", (pid,))["facts"])

    # ---------------------------------------------------------------------------- assets
    def import_file(self, pid: int, path: str, copy_into: Optional[str] = None, label: str = "") -> Dict[str, Any]:
        """Validates with ffprobe + a decode check. Corrupt or unsupported files are recorded with a readable error
        instead of failing the whole import."""
        path = os.path.abspath(path)
        kind = media.kind_of(path)
        st = os.stat(path)
        rec: Dict[str, Any] = {"project_id": pid, "path": path, "size": st.st_size, "mtime": st.st_mtime, "kind": kind,
                               "label": label or os.path.splitext(os.path.basename(path))[0]}
        try:
            if kind == "other":
                raise media.MediaError("unsupported file type %s" % os.path.splitext(path)[1])
            pr = media.probe(path)
            if kind == "video" and not pr.get("has_video"):
                raise media.MediaError("no video stream")
            if kind == "audio" and not pr.get("has_audio"):
                raise media.MediaError("no audio stream")
            media.decode_check(path)
            if copy_into:
                os.makedirs(copy_into, exist_ok=True)
                dst = os.path.join(copy_into, os.path.basename(path))
                if not os.path.exists(dst):
                    shutil.copy2(path, dst + ".partial")
                    os.replace(dst + ".partial", dst)
                rec["path"] = path = dst
            rec.update({"probe": pr, "status": "ok", "error": None, "hash": media.sha256(path)})
        except Exception as exc:  # noqa: BLE001
            rec.update({"probe": {}, "status": "error", "error": str(exc), "hash": ""})
        rec["id"] = self.db.x(
            "INSERT INTO assets(project_id,path,size,mtime,hash,kind,probe,status,error,label,created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (pid, rec["path"], rec["size"], rec["mtime"], rec["hash"], kind,
                                                json.dumps(rec["probe"]), rec["status"], rec["error"], rec["label"],
                                                time.time()))
        return rec

    def assets(self, pid: int) -> List[Dict[str, Any]]:
        out = []
        for r in self.db.q("SELECT * FROM assets WHERE project_id=? ORDER BY id", (pid,)):
            d = dict(r)
            d["probe"] = json.loads(d["probe"] or "{}")
            out.append(d)
        return out

    def asset(self, aid: int) -> Dict[str, Any]:
        d = dict(self.db.one("SELECT * FROM assets WHERE id=?", (aid,)))
        d["probe"] = json.loads(d["probe"] or "{}")
        return d

    def check(self, aid: int) -> str:
        """ok | missing | changed (size/mtime differ, confirmed by hash) - nothing is modified."""
        a = self.asset(aid)
        if not os.path.exists(a["path"]):
            return "missing"
        st = os.stat(a["path"])
        if st.st_size != a["size"] or abs(st.st_mtime - a["mtime"]) > 2:
            if not a["hash"] or media.sha256(a["path"]) != a["hash"]:
                return "changed"
        return "ok"

    def relink(self, aid: int, new_path: str, allow_changed: bool = False) -> None:
        a = self.asset(aid)
        h = media.sha256(new_path)
        if a["hash"] and h != a["hash"] and not allow_changed:
            raise media.MediaError("the new file has different content (hash mismatch)")
        st = os.stat(new_path)
        self.db.x("UPDATE assets SET path=?,size=?,mtime=?,hash=? WHERE id=?",
                  (os.path.abspath(new_path), st.st_size, st.st_mtime, h, aid))

    def find_moved(self, aid: int, folders: List[str]) -> Optional[str]:
        """Looks for a missing file by name + size, confirmed by hash."""
        a = self.asset(aid)
        name = os.path.basename(a["path"])
        for root in folders:
            for d, _, files in os.walk(root):
                if name in files:
                    p = os.path.join(d, name)
                    if os.path.getsize(p) == a["size"] and media.sha256(p) == a["hash"]:
                        return p
        return None

    def build_cache(self, aid: int, proxies: bool = True) -> Dict[str, str]:
        """Thumbnails, waveform and proxies live in the cache dir; they can be deleted and rebuilt at any time."""
        a = self.asset(aid)
        if a["status"] != "ok":
            return {}
        base = os.path.join(self.cache, a["hash"][:16])
        out: Dict[str, str] = {}
        if a["kind"] in ("video", "image"):
            out["thumb"] = media.thumbnail(a["path"], base + ".jpg", at=min(1.0, a["probe"].get("duration", 1) / 3))
        if a["kind"] == "video" and proxies:
            out["proxy"] = media.proxy(a["path"], base + "_proxy.mp4")
        if a["probe"].get("has_audio"):
            wf = base + "_wave.json"
            with open(wf, "w") as f:
                json.dump(media.waveform(a["path"]), f)
            out["waveform"] = wf
        self.db.x("UPDATE assets SET thumb=?, proxy=?, waveform=? WHERE id=?",
                  (out.get("thumb"), out.get("proxy"), out.get("waveform"), aid))
        return out

    def cache_size(self) -> int:
        return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(self.cache) for f in fs)

    def clean_cache(self) -> int:
        """Deletes only reconstructable cache files (thumbnails, proxies, waveforms, temp renders)."""
        n = 0
        for d, _, fs in os.walk(self.cache):
            for f in fs:
                if f.endswith((".jpg", "_proxy.mp4", "_wave.json", ".partial.mp4", ".png")):
                    try:
                        os.remove(os.path.join(d, f))
                        n += 1
                    except OSError:
                        pass
        self.db.x("UPDATE assets SET thumb=NULL, proxy=NULL, waveform=NULL")
        return n
