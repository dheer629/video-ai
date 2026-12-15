"""Media tools: FFmpeg/ffprobe discovery, probing, decode checks, content hashes, thumbnails, proxies, waveforms and
hardware-encoder self-tests. Every FFmpeg call passes an argument list (never a shell string)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v", ".mkv"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}
AUDIO_EXT = {".wav", ".mp3", ".aac", ".m4a"}
NOWIN = 0x08000000 if sys.platform == "win32" else 0


class MediaError(RuntimeError):
    pass


def _bundled_dir() -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                                                                 else __file__))
    return os.path.join(base, "ffmpeg")


def tool(name: str) -> str:
    """Bundled copy first (so other FFmpeg installs are never touched or relied on), then VIDEOSTUDIO_FFMPEG, then PATH."""
    exe = name + (".exe" if sys.platform == "win32" else "")
    for d in (_bundled_dir(), os.environ.get("VIDEOSTUDIO_FFMPEG", "")):
        if d and os.path.isfile(os.path.join(d, exe)):
            return os.path.join(d, exe)
    found = shutil.which(name)
    if not found:
        raise MediaError("%s not found - reinstall Video Studio (it ships its own FFmpeg)" % name)
    return found


def run(args: List[str], timeout: float = 600, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NOWIN)
    if check and r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise MediaError("%s failed: %s" % (os.path.basename(args[0]), " | ".join(err) or "exit %d" % r.returncode))
    return r


def version() -> str:
    try:
        return run([tool("ffmpeg"), "-hide_banner", "-version"], 20).stdout.decode().splitlines()[0]
    except Exception:  # noqa: BLE001
        return "unknown"


_MAJOR: Optional[int] = None


def major() -> int:
    """FFmpeg major version (8 for N-/git builds whose number cannot be read)."""
    global _MAJOR
    if _MAJOR is None:
        import re
        m = re.search(r"version (?:n)?(\d+)\.", version())
        _MAJOR = int(m.group(1)) if m else 8
    return _MAJOR


def script_args(path: str) -> List[str]:
    """Filter graph from a file: '-/filter_complex' since FFmpeg 7, '-filter_complex_script' before."""
    return ["-/filter_complex", path] if major() >= 7 else ["-filter_complex_script", path]


def kind_of(path: str) -> str:
    e = os.path.splitext(path)[1].lower()
    return "video" if e in VIDEO_EXT else "image" if e in IMAGE_EXT else "audio" if e in AUDIO_EXT else "other"


def sha256(path: str, chunk: int = 4 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _frac(s: Optional[str]) -> Optional[Fraction]:
    try:
        n, d = (s or "0/0").split("/")
        return Fraction(int(n), int(d)) if int(d) else None
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: str) -> Dict[str, Any]:
    """Normalized stream facts: display size after rotation, fps (and VFR flag), HDR, audio presence, duration."""
    r = run([tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], 60)
    d = json.loads(r.stdout or b"{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    fmt = d.get("format", {})
    out: Dict[str, Any] = {"format": fmt.get("format_name"), "duration": float(fmt.get("duration") or 0),
                           "has_video": v is not None, "has_audio": a is not None}
    if v:
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(round(float(sd["rotation"])))
        rot = int((v.get("tags") or {}).get("rotate", rot) or 0) if not rot else rot
        rot = (-rot) % 360                               # display matrix is counter-clockwise
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        dw, dh = (h, w) if rot in (90, 270) else (w, h)
        rf, af = _frac(v.get("r_frame_rate")), _frac(v.get("avg_frame_rate"))
        trc = v.get("color_transfer") or ""
        out.update({"codec": v.get("codec_name"), "width": w, "height": h, "rotation": rot, "display_w": dw,
                    "display_h": dh, "orientation": "portrait" if dh > dw else "landscape" if dw > dh else "square",
                    "fps": str(af or rf or Fraction(30)), "vfr": bool(rf and af and abs(float(rf - af)) > 0.01),
                    "pix_fmt": v.get("pix_fmt"), "hdr": trc in ("smpte2084", "arib-std-b67"), "color_transfer": trc,
                    "vduration": float(v.get("duration") or out["duration"] or 0)})
    if a:
        out.update({"acodec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate") or 0),
                    "channels": int(a.get("channels") or 0)})
    return out


def decode_check(path: str, seconds: float = 2.0) -> None:
    """Decodes the start of the file (and for short files all of it): catches truncated or corrupt media early."""
    r = run([tool("ffmpeg"), "-v", "error", "-xerror", "-t", str(seconds), "-i", path, "-f", "null", "-"], 120, check=False)
    if r.returncode != 0:
        msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MediaError("cannot decode: %s" % (msg[-1] if msg else "exit %d" % r.returncode))


def thumbnail(path: str, out: str, at: float = 0.5, width: int = 320) -> str:
    os.makedirs(os.path.dirname(out), exist_ok=True)
    args = [tool("ffmpeg"), "-v", "error", "-y"]
    if kind_of(path) == "video":
        args += ["-ss", "%.3f" % at]
    args += ["-i", path, "-frames:v", "1", "-vf", "scale=%d:-2" % width, out]
    run(args, 60)
    return out


def proxy(path: str, out: str, height: int = 540) -> str:
    """Lightweight, seek-friendly playback copy (all-keyframe-ish GOP). Originals are always used for final renders."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".partial.mp4"
    enc = encoder_for_preview()
    q = ["-preset", "veryfast", "-crf", "28"] if enc == "libx264" else ["-b:v", "1500k"]
    run([tool("ffmpeg"), "-v", "error", "-y", "-i", path, "-vf", "scale=-2:%d,format=yuv420p" % height,
         "-c:v", enc] + q + ["-g", "15", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", tmp], 1800)
    os.replace(tmp, out)
    return out


def waveform(path: str, points: int = 800) -> List[float]:
    """Peak envelope (0..1) for drawing; 8 kHz mono is plenty for a timeline lane."""
    r = run([tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], 600,
            check=False)
    import array
    a = array.array("h")
    a.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    if not a:
        return []
    step = max(1, len(a) // points)
    return [round(max(abs(x) for x in a[i:i + step]) / 32768.0, 3) for i in range(0, len(a), step)][:points]


# ------------------------------------------------------------------------------------------ encoders
_ENC: Optional[Dict[str, bool]] = None
HW = {"nvenc": "h264_nvenc", "qsv": "h264_qsv", "amf": "h264_amf"}


def encoders(refresh: bool = False) -> Dict[str, bool]:
    """Which H.264 encoders actually WORK here: listed by FFmpeg AND passing a tiny encode + decode self-test.
    NVENC, Quick Sync and AMF are separate capabilities; software is always tried."""
    global _ENC
    if _ENC is not None and not refresh:
        return _ENC
    listed = run([tool("ffmpeg"), "-hide_banner", "-encoders"], 30).stdout.decode("utf-8", "replace")
    res: Dict[str, bool] = {}
    for key, enc in [("x264", "libx264"), ("openh264", "libopenh264")] + list(HW.items()):
        if (" %s " % enc) not in listed:
            res[key] = False
            continue
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "t.mp4")
            r = run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=256x144:d=0.5:r=30",
                     "-c:v", enc, "-pix_fmt", "yuv420p", f], 60, check=False)
            ok = r.returncode == 0 and os.path.exists(f) and run([tool("ffmpeg"), "-v", "error", "-i", f, "-f", "null", "-"],
                                                                 60, check=False).returncode == 0
            res[key] = bool(ok)
    _ENC = res
    return res


def pick_encoder(prefer: str = "auto") -> Tuple[str, List[str]]:
    """(encoder, quality args). prefer: auto|cpu|nvenc|qsv|amf. Falls back explicitly to CPU when a GPU path fails."""
    e = encoders()
    if prefer in HW and e.get(prefer):
        return HW[prefer], {"nvenc": ["-preset", "p5", "-cq", "21", "-b:v", "0"],
                            "qsv": ["-global_quality", "22"], "amf": ["-quality", "quality", "-qp_i", "21", "-qp_p", "23"]}[prefer]
    if e.get("x264"):
        return "libx264", ["-preset", "medium", "-crf", "20", "-profile:v", "high"]
    if e.get("openh264"):
        return "libopenh264", ["-b:v", "8M"]
    for k in ("nvenc", "qsv", "amf"):
        if e.get(k):
            return pick_encoder(k)
    raise MediaError("no working H.264 encoder in this FFmpeg build")


def encoder_for_preview() -> str:
    e = encoders()
    return "libx264" if e.get("x264") else pick_encoder()[0]
