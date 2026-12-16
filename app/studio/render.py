"""Timeline -> FFmpeg. Preview and export use this same compiler (preview only scales down at the very end), so
cuts, text and transitions match. Exports are written to a temp file on the destination volume, fully decoded and
validated (duration, streams, profile, loudness), then atomically renamed. A failed retry never touches a completed
export."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from fractions import Fraction
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import media, textcards
from .timeline import Item, Timeline

PRESETS = {
    "vertical_1080": {"w": 1080, "h": 1920, "label": "Vertical 1080×1920 (Reels/Shorts)"},
    "square_1080": {"w": 1080, "h": 1080, "label": "Square 1080×1080"},
    "landscape_1080": {"w": 1920, "h": 1080, "label": "Landscape 1920×1080"},
    "vertical_2160": {"w": 2160, "h": 3840, "label": "Vertical 4K"},
}
LOUDNESS = {"I": -14.0, "TP": -1.0, "LRA": 11.0}
XFADES = {"fade", "fadeblack", "smoothleft", "smoothright", "smoothup", "smoothdown", "slideleft", "slideright",
          "slideup", "wipeleft", "circleopen", "dissolve", "hblur", "zoomin"}
EASE = "pow(1-min(max((t-%s)/%s,0),1),3)"      # ease-out cubic: 1 at the start of the move, 0 at its end


class Cancelled(Exception):
    pass


def _f(x: Fraction) -> str:
    return "%.6f" % float(x)


def _atempo(speed: float) -> str:
    """atempo accepts 0.5..2.0 per stage: chain stages for other speeds."""
    parts, s = [], float(speed)
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append("atempo=%.5f" % s)
    return ",".join(parts)


class Graph:
    def __init__(self, tl: Timeline, assets: Dict[int, Dict[str, Any]], work: str, preview: bool = False):
        self.tl, self.assets, self.work, self.preview = tl, assets, work, preview
        self.inputs: List[List[str]] = []
        self.filters: List[str] = []
        self.afilters: List[str] = []          # audio-only part (also used alone for the loudness measurement)
        self.warnings: List[str] = []
        self.n = 0

    def inp(self, args: List[str]) -> int:
        self.inputs.append(args)
        return len(self.inputs) - 1

    def label(self, p: str) -> str:
        self.n += 1
        return "%s%d" % (p, self.n)

    # ---------------------------------------------------------------------------------- video
    def geom(self, it: Item, src: str) -> str:
        W, H = self.tl.width, self.tl.height
        rot = {90: "transpose=1,", 180: "hflip,vflip,", 270: "transpose=2,"}.get(it.rotate % 360, "")
        c = it.crop
        if c.mode == "contain":
            a, b, bg, fg, out = (self.label("ca"), self.label("cb"), self.label("bg"), self.label("fg"), self.label("g"))
            self.filters.append("[%s]%ssplit[%s][%s]" % (src, rot, a, b))
            self.filters.append("[%s]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,boxblur=24:2,"
                                "eq=brightness=-0.12[%s]" % (a, W // 4, H // 4, W // 4, H // 4, bg))
            self.filters.append("[%s]scale=%d:%d,setsar=1[%s]" % (bg, W, H, bg + "s"))
            self.filters.append("[%s]scale=%d:%d:force_original_aspect_ratio=decrease,setsar=1[%s]" % (b, W, H, fg))
            self.filters.append("[%s][%s]overlay=(W-w)/2:(H-h)/2[%s]" % (bg + "s", fg, out))
            return out
        motion = (it.style or {}).get("motion") or {}
        keys = c.keys or []
        if motion or len(keys) > 1:
            return self.kenburns(it, src, rot, motion, keys)
        z = max(1.0, float(c.zoom))
        sw, sh = int(W * z) // 2 * 2, int(H * z) // 2 * 2
        out = self.label("g")
        self.filters.append("[%s]%sscale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d:(iw-%d)*%.4f:(ih-%d)*%.4f,"
                            "setsar=1[%s]" % (src, rot, sw, sh, W, H, W, min(1, max(0, c.x)), H, min(1, max(0, c.y)), out))
        return out

    def kenburns(self, it: Item, src: str, rot: str, motion: Dict[str, Any], keys: List[Dict[str, float]]) -> str:
        """Pan that follows the subject (per-frame crop position, piecewise-linear between analysis keys) and an eased
        push-in / pull-back (zoompan). Worked at 2x size so the motion is sub-pixel smooth."""
        W, H = self.tl.width, self.tl.height
        U = 2
        z0, z1 = float(motion.get("z0", 1.0)), float(motion.get("z1", 1.0))
        slack = 1.0 + max(0.0, max(z0, z1) - 1.0) * 0.5 + 0.02
        cw, ch = W * U, H * U
        sw, sh = int(cw * slack) // 2 * 2, int(ch * slack) // 2 * 2
        sp = float(it.speed or 1.0)

        def piece(axis: str) -> str:
            pts = [(float(k["t"]) / sp, float(k[axis])) for k in keys] or [(0.0, float(getattr(it.crop, axis)))]
            if len(pts) == 1:
                return "%.4f" % pts[0][1]
            expr = "%.4f" % pts[-1][1]
            for (t0, v0), (t1, v1) in reversed(list(zip(pts, pts[1:]))):
                expr = "if(lt(t,%.3f),%.4f+(%.4f)*(t-%.3f)/%.3f,%s)" % (t1, v0, v1 - v0, t0, max(1e-3, t1 - t0), expr)
            return expr
        x = "max(0,min(iw-ow,(%s)*iw-ow/2))" % piece("x")
        y = "max(0,min(ih-oh,(%s)*ih-oh/2))" % piece("y")
        n = max(1, it.length - 1)
        P = "min(on/%d,1)" % n
        z = "%.4f+(%.4f)*%s*%s*(3-2*%s)" % (z0, z1 - z0, P, P, P)
        out = self.label("g")
        self.filters.append(
            "[%s]%sscale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic,crop=%d:%d:'%s':'%s',setsar=1,"
            "zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=%s,setsar=1[%s]" % (
                src, rot, sw, sh, cw, ch, x, y, z, W, H, self.tl.fps, out))
        return out

    def video_item(self, it: Item) -> str:
        fps = self.tl.fps
        dur = self.tl.secs(it.length)
        src_dur = dur * Fraction(it.speed).limit_denominator(1000)
        k = None
        if it.kind == "clip":
            a = self.assets[it.asset]
            k = self.inp(["-ss", _f(Fraction(it.src_in)), "-t", _f(src_dur + Fraction(1, 5)), "-i", a["path"]])
            pre = "[%d:v]trim=duration=%s,setpts=(PTS-STARTPTS)/%.5f,fps=%s" % (k, _f(src_dur), it.speed, fps)
        elif it.kind == "image":
            a = self.assets[it.asset]
            k = self.inp(["-loop", "1", "-framerate", str(fps), "-t", _f(dur + Fraction(1, 5)), "-i", a["path"]])
            pre = "[%d:v]fps=%s,setpts=PTS-STARTPTS" % (k, fps)
        elif it.kind == "card":
            png = os.path.join(self.work, "card_%s.png" % textcards.key(it.style, self.tl.width, self.tl.height))
            if not os.path.exists(png):
                textcards.render_card(it.style, self.tl.width, self.tl.height, png, it.style.get("logo", ""))
            k = self.inp(["-loop", "1", "-framerate", str(fps), "-t", _f(dur + Fraction(1, 5)), "-i", png])
            pre = "[%d:v]fps=%s,setpts=PTS-STARTPTS" % (k, fps)
        else:  # gap
            k = self.inp(["-f", "lavfi", "-t", _f(dur + Fraction(1, 5)), "-i",
                          "color=c=black:s=%dx%d:r=%s" % (self.tl.width, self.tl.height, fps)])
            pre = "[%d:v]setpts=PTS-STARTPTS" % k
        src = self.label("s")
        self.filters.append(pre + "[%s]" % src)
        if it.kind == "clip" and (it.style or {}).get("stabilize"):
            st_ = self.label("st")
            self.filters.append("[%s]deshake=rx=32:ry=32:edge=mirror[%s]" % (src, st_))
            src = st_
        g = self.geom(it, src) if it.kind in ("clip", "image") else src
        col = it.color or {}
        chain = ""
        if it.kind in ("clip", "image") and col:
            chain = "eq=saturation=%.3f:contrast=%.3f:brightness=%.3f:gamma=%.3f," % (
                col.get("saturation", 1), col.get("contrast", 1), col.get("brightness", 0), col.get("gamma", 1.0))
            gr = (it.style or {}).get("grade") or {}
            if gr.get("curves"):
                chain += "curves=all='%s'," % gr["curves"]
            if gr.get("warmth"):
                w_ = float(gr["warmth"])
                chain += "colorbalance=rm=%.3f:bm=%.3f:rh=%.3f:bh=%.3f," % (w_, -w_, w_ / 2, -w_ / 2)
            if gr.get("vignette"):
                chain += "vignette=a=%.3f," % (0.3 + float(gr["vignette"]) * 1.4)
            if gr.get("grain"):
                chain += "noise=alls=%d:allf=t," % int(gr["grain"])
        fades = ""
        if it.fade_in:
            fades += "fade=t=in:st=0:d=%s," % _f(self.tl.secs(it.fade_in))
        if it.fade_out:
            fades += "fade=t=out:st=%s:d=%s," % (_f(dur - self.tl.secs(it.fade_out)), _f(self.tl.secs(it.fade_out)))
        out = self.label("v")
        # tpad clones the last frame if the source is shorter than the slot, so every item is EXACTLY its length
        self.filters.append("[%s]%s%sformat=yuv420p,fps=%s,tpad=stop_mode=clone:stop_duration=%s,trim=end_frame=%d,"
                            "setpts=PTS-STARTPTS,settb=AVTB[%s]" % (g, chain, fades, fps, _f(dur), it.length, out))
        if it.kind == "clip":
            have = Fraction(self.assets[it.asset]["probe"].get("vduration") or 0).limit_denominator(1000) - Fraction(it.src_in)
            if have < src_dur - Fraction(1, 10):
                self.warnings.append("'%s' is %.1f s shorter than its slot: last frame held" % (
                    it.label, float(src_dur - have)))
        if it.illustrative:
            out = self.overlay_text(out, "Illustrative footage", {"size": 30, "fg": "#FFFFFF", "bg": "#00000099",
                                                                    "pos": "top"}, 0, it.length, relative=True)
        return out

    def video_track(self) -> Tuple[str, int]:
        items = sorted([i for t in self.tl.tracks if t.kind == "video" and not t.muted for i in t.items],
                       key=lambda i: i.start)
        if not items:
            raise media.MediaError("the timeline has no video")
        seq: List[Tuple[Item, int]] = []      # (item, overlap with previous)
        end = 0
        for it in items:
            if it.start > end:
                seq.append((Item("gap", "gap", end, it.start - end), 0))
                end = it.start
            ov = max(0, end - it.start)
            if ov >= it.length:
                self.warnings.append("'%s' is hidden under the previous clip" % it.label)
                continue
            seq.append((it, ov))
            end = it.start + it.length
        cur, cur_len = None, 0
        for it, ov in seq:
            v = self.video_item(it)
            if cur is None:
                cur, cur_len = v, it.length
                continue
            out = self.label("x")
            if ov > 0:
                tt = (it.style or {}).get("transition_type", "fade")
                tt = tt if tt in XFADES else "fade"
                self.filters.append("[%s][%s]xfade=transition=%s:duration=%s:offset=%s[%s]" % (
                    cur, v, tt, _f(self.tl.secs(ov)), _f(self.tl.secs(cur_len - ov)), out))
                cur_len += it.length - ov
            else:
                self.filters.append("[%s][%s]concat=n=2:v=1:a=0[%s]" % (cur, v, out))
                cur_len += it.length
            cur = out
        return cur, cur_len

    # ---------------------------------------------------------------------------------- text
    def overlay_png(self, base: str, png: str, start: int, length: int, anim: str = "", fade: bool = True,
                    opacity: float = 1.0) -> str:
        """Full-frame transparent PNG over the video between start and start+length, with an entrance animation."""
        W, H = self.tl.width, self.tl.height
        total = self.tl.secs(max(self.tl.length, start + length))
        k = self.inp(["-loop", "1", "-framerate", str(self.tl.fps), "-t", _f(total + 1), "-i", png])
        s, e = self.tl.secs(start), self.tl.secs(start + length)
        fd = min(Fraction(1, 4) if anim != "pop" else Fraction(1, 6), (e - s) / 4)
        t = self.label("t")
        f = "[%d:v]format=rgba" % k
        if opacity < 1:
            f += ",colorchannelmixer=aa=%.3f" % opacity
        if fade:
            f += ",fade=t=in:st=%s:d=%s:alpha=1,fade=t=out:st=%s:d=%s:alpha=1" % (_f(s), _f(fd), _f(e - fd), _f(fd))
        self.filters.append(f + "[%s]" % t)
        y = "0"
        if anim == "rise":
            y = "%d*%s" % (int(H * 0.035), EASE % (_f(s), "0.55"))
        elif anim == "pop":
            y = "%d*%s" % (int(H * 0.02), EASE % (_f(s), "0.28"))
        out = self.label("o")
        self.filters.append("[%s][%s]overlay=x=0:y='%s':enable='between(t,%s,%s)':shortest=0:eof_action=pass[%s]" % (
            base, t, y, _f(s), _f(e), out))
        return out

    def overlay_text(self, base: str, text: str, style: Dict[str, Any], start: int, length: int,
                     relative: bool = False) -> str:
        W, H = self.tl.width, self.tl.height
        anim = style.get("anim", "")
        if anim == "words" and len(text.split()) > 1 and length > 30:
            # word-by-word reveal: each prefix is its own layer; the full line stays until the end
            words = text.split()
            dt = max(4, min(10, int(length * 0.45 / len(words))))
            for i in range(1, len(words) + 1):
                sub = " ".join(words[:i])
                png = os.path.join(self.work, "text_%s.png" % textcards.key(sub, style, W, H, text))
                if not os.path.exists(png):
                    self.warnings += textcards.render_text(sub, style, W, H, png, layout_text=text)
                s0 = start + (i - 1) * dt
                ln = dt if i < len(words) else length - (i - 1) * dt
                base = self.overlay_png(base, png, s0, ln, "rise" if i == 1 else "",
                                        fade=False if 1 < i < len(words) else True)
            return base
        png = os.path.join(self.work, "text_%s.png" % textcards.key(text, style, W, H))
        if not os.path.exists(png):
            self.warnings += textcards.render_text(text, style, W, H, png)
        return self.overlay_png(base, png, start, length, anim)

    def overlay_logo(self, base: str, it: Item) -> str:
        W, H = self.tl.width, self.tl.height
        st = it.style or {}
        png = os.path.join(self.work, "logo_%s.png" % textcards.key(st, W, H))
        if not os.path.exists(png):
            textcards.render_logo(st.get("png", ""), W, H, png, st.get("width", 0.5), st.get("pos", "upper"))
        return self.overlay_png(base, png, it.start, it.length, st.get("anim", "pop"))

    def watermark(self, base: str, wm: Dict[str, Any]) -> str:
        W, H = self.tl.width, self.tl.height
        png = os.path.join(self.work, "wm_%s.png" % textcards.key(wm, W, H))
        if not os.path.exists(png):
            textcards.render_logo(wm.get("png", ""), W, H, png, wm.get("width", 0.2), "corner")
        return self.overlay_png(base, png, 0, int(wm.get("until") or self.tl.length), "", True,
                                float(wm.get("opacity", 0.85)))

    # ---------------------------------------------------------------------------------- audio
    def audio(self, total: int) -> Optional[str]:
        voice, music = [], []
        for t in self.tl.tracks:
            if t.muted:
                continue
            for it in t.items:
                if it.muted or it.volume <= 0 or it.asset is None:
                    continue
                a = self.assets.get(it.asset) or {}
                if not a.get("probe", {}).get("has_audio"):
                    continue
                dur = self.tl.secs(it.length)
                fi, fo = self.tl.secs(it.fade_in), self.tl.secs(it.fade_out)
                if t.kind == "video" and it.kind == "clip":
                    src_dur = dur * Fraction(it.speed).limit_denominator(1000)
                    k = self.inp(["-ss", _f(Fraction(it.src_in)), "-t", _f(src_dur + Fraction(1, 5)), "-i", a["path"]])
                    head = "[%d:a]atrim=duration=%s,asetpts=PTS-STARTPTS,%s" % (k, _f(src_dur), _atempo(it.speed))
                    fi, fo = max(fi, Fraction(1, 20)), max(fo, Fraction(1, 20))      # short fades: no clicks
                elif t.kind == "audio":
                    k = self.inp(["-stream_loop", "-1", "-ss", _f(Fraction(it.src_in)), "-i", a["path"]])
                    head = "[%d:a]atrim=duration=%s,asetpts=PTS-STARTPTS" % (k, _f(dur))
                else:
                    continue
                ms = int(self.tl.secs(it.start) * 1000)
                lab = self.label("a")
                f = head + ",aresample=48000,aformat=channel_layouts=stereo,volume=%.3f" % it.volume
                if fi:
                    f += ",afade=t=in:st=0:d=%s" % _f(fi)
                if fo:
                    f += ",afade=t=out:st=%s:d=%s" % (_f(dur - fo), _f(fo))
                f += ",adelay=%d|%d[%s]" % (ms, ms, lab)
                self.afilters.append(f)
                (music if it.duck else voice).append(lab)
        if not voice and not music:
            return None
        def mix(labels):
            if len(labels) == 1:
                return labels[0]
            o = self.label("m")
            self.afilters.append("%samix=inputs=%d:normalize=0:dropout_transition=0[%s]" % (
                "".join("[%s]" % l for l in labels), len(labels), o))
            return o
        if voice and music:
            v, m = mix(voice), mix(music)
            v1, v2, d, o = self.label("vs"), self.label("vk"), self.label("dk"), self.label("mx")
            self.afilters.append("[%s]asplit=2[%s][%s]" % (v, v1, v2))
            self.afilters.append("[%s][%s]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[%s]" % (m, v2, d))
            self.afilters.append("[%s][%s]amix=inputs=2:normalize=0:dropout_transition=0[%s]" % (v1, d, o))
            out = o
        else:
            out = mix(voice or music)
        fin = self.label("af")
        self.afilters.append("[%s]apad,atrim=end=%s,asetpts=PTS-STARTPTS[%s]" % (out, _f(self.tl.secs(total)), fin))
        return fin


def build(tl: Timeline, assets: Dict[int, Dict[str, Any]], work: str, preview: bool = False):
    os.makedirs(work, exist_ok=True)
    g = Graph(tl, assets, work, preview)
    v, vlen = g.video_track()
    wm = tl.meta.get("watermark")
    if wm and wm.get("png") and os.path.exists(wm["png"]):
        v = g.watermark(v, wm)
    for t in tl.tracks:
        if t.kind in ("overlay", "caption") and not t.muted:
            for it in sorted(t.items, key=lambda i: i.start):
                if it.kind == "text" and it.text.strip():
                    v = g.overlay_text(v, it.text, it.style, it.start, it.length)
                elif it.kind == "logo" and (it.style or {}).get("png") and os.path.exists(it.style["png"]):
                    v = g.overlay_logo(v, it)
    if preview:
        pv = g.label("pv")
        g.filters.append("[%s]scale=%d:%d[%s]" % (v, tl.width // 2 // 2 * 2, tl.height // 2 // 2 * 2, pv))
        v = pv
    a = g.audio(vlen)
    return g, v, a, vlen


def _kill_tree(p: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=media.NOWIN)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:  # noqa: BLE001
        p.kill()


def _ffmpeg(args: List[str], total_s: float, progress: Callable[[float], None], cancel: Callable[[], bool],
            timeout: float) -> str:
    kw = {"creationflags": media.NOWIN} if sys.platform == "win32" else {"start_new_session": True}
    p = subprocess.Popen(args + ["-progress", "pipe:1", "-nostats"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         **kw)
    err: List[bytes] = []
    import threading
    th = threading.Thread(target=lambda: err.extend(p.stderr.readlines()), daemon=True)
    th.start()
    t0 = time.time()
    for line in iter(p.stdout.readline, b""):
        if cancel():
            _kill_tree(p)
            raise Cancelled()
        if time.time() - t0 > timeout:
            _kill_tree(p)
            raise media.MediaError("render timed out after %d s" % timeout)
        if line.startswith(b"out_time_us=") and total_s > 0:
            try:
                progress(min(0.999, int(line.split(b"=")[1]) / 1e6 / total_s))
            except ValueError:
                pass
    p.wait()
    th.join(5)
    text = b"".join(err).decode("utf-8", "replace")
    if p.returncode != 0:
        raise media.MediaError("FFmpeg failed: " + " | ".join(text.strip().splitlines()[-4:]))
    return text


def measure_loudness(g: "Graph", a: str, total: float, cancel) -> Optional[Dict[str, str]]:
    args = [media.tool("ffmpeg"), "-v", "info", "-y"]
    for i in g.inputs:
        args += i
    fc = ";".join(g.afilters + ["[%s]loudnorm=I=%.1f:TP=%.1f:LRA=%.1f:print_format=json[ln]" % (
        a, LOUDNESS["I"], LOUDNESS["TP"], LOUDNESS["LRA"])])
    script = os.path.join(g.work, "graph_loudness.txt")         # long graphs would exceed the Windows command line
    with open(script, "w", encoding="utf-8") as f:
        f.write(fc)
    args += media.script_args(script) + ["-map", "[ln]", "-f", "null", "-"]
    text = _ffmpeg(args, total, lambda x: None, cancel, 1800)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", text, re.S)
    return json.loads(m.group(0)) if m else None


def render(tl: Timeline, assets: Dict[int, Dict[str, Any]], out: str, work: str, preset: str = "vertical_1080",
           preview: bool = False, encoder: str = "auto", progress: Callable[[float], None] = lambda x: None,
           cancel: Callable[[], bool] = lambda: False, timeout: float = 4 * 3600) -> Dict[str, Any]:
    pr = PRESETS[preset]
    if (tl.width, tl.height) != (pr["w"], pr["h"]):
        tl = Timeline.from_json(tl.to_json())
        tl.width, tl.height = pr["w"], pr["h"]
    t0 = time.time()
    g, v, a, vlen = build(tl, assets, work, preview)
    total = float(tl.secs(vlen))
    ln = None
    if a and not preview:
        ln = measure_loudness(g, a, total, cancel)
    fc = list(g.filters) + list(g.afilters)
    if a:
        if ln:
            fc.append("[%s]loudnorm=I=%.1f:TP=%.1f:LRA=%.1f:measured_I=%s:measured_TP=%s:measured_LRA=%s:"
                      "measured_thresh=%s:offset=%s:linear=true,aresample=192000,alimiter=limit=0.84:attack=1:release=60:level=disabled,"
                      "aresample=48000[aout]" % (
                          a, LOUDNESS["I"], LOUDNESS["TP"], LOUDNESS["LRA"], ln["input_i"], ln["input_tp"],
                          ln["input_lra"], ln["input_thresh"], ln["target_offset"]))
        else:
            fc.append("[%s]aresample=48000[aout]" % a)
    else:
        k = len(g.inputs)
        g.inputs.append(["-f", "lavfi", "-t", "%.3f" % total, "-i", "anullsrc=r=48000:cl=stereo"])
        fc.append("[%d:a]anull[aout]" % k)
    if preview:
        enc, q = media.encoder_for_preview(), []
        q = ["-preset", "ultrafast", "-crf", "30"] if enc == "libx264" else ["-b:v", "2M"]
    else:
        enc, q = media.pick_encoder(encoder)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out + ".partial.mp4"
    args = [media.tool("ffmpeg"), "-v", "error", "-y"]
    for i in g.inputs:
        args += i
    script = os.path.join(work, "graph.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(fc))
    args += media.script_args(script) + ["-map", "[%s]" % v, "-map", "[aout]",
             "-c:v", enc] + q + ["-pix_fmt", "yuv420p", "-r", str(tl.fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                                 "-movflags", "+faststart", "-t", "%.6f" % total, tmp]
    try:
        _ffmpeg(args, total, progress, cancel, timeout)
        val = validate(tmp, tl, total, expect_audio=True, check_loudness=bool(a) and not preview)
        if not val["ok"]:
            raise media.MediaError("export failed validation: " + "; ".join(val["problems"]))
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    progress(1.0)
    return {"output": out, "seconds": round(time.time() - t0, 2), "duration": total, "encoder": enc,
            "warnings": g.warnings, "validation": val, "loudness_pass1": ln, "preset": preset, "preview": preview}


def validate(path: str, tl: Timeline, total: float, expect_audio: bool = True, check_loudness: bool = False) -> Dict[str, Any]:
    """Full decode of the result + profile checks. Loudness is measured on the decoded output."""
    pr = media.probe(path)
    probs = []
    fd = 1.0 / float(tl.fps)
    if abs(pr.get("duration", 0) - total) > fd + 0.06:
        probs.append("duration %.3f s, expected %.3f s" % (pr.get("duration", 0), total))
    if pr.get("codec") != "h264":
        probs.append("video codec %s" % pr.get("codec"))
    if pr.get("pix_fmt") != "yuv420p":
        probs.append("pixel format %s" % pr.get("pix_fmt"))
    if (pr.get("width"), pr.get("height")) not in ((tl.width, tl.height), (tl.width // 2 // 2 * 2, tl.height // 2 // 2 * 2)):
        probs.append("size %sx%s" % (pr.get("width"), pr.get("height")))
    if expect_audio and not pr.get("has_audio"):
        probs.append("no audio stream")
    r = media.run([media.tool("ffmpeg"), "-v", "info", "-nostats", "-xerror", "-i", path] +
                  (["-filter_complex", "[0:a]ebur128=peak=true[o]", "-map", "[o]"] if check_loudness else []) +
                  ["-map", "0:v", "-f", "null", "-"], 3600, check=False)
    txt = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0:
        probs.append("decode error: " + " | ".join(txt.strip().splitlines()[-2:]))
    loud = {}
    if check_loudness:
        mi = re.findall(r"I:\s+(-?[\d.]+) LUFS", txt)
        mp = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", txt)
        if mi:
            loud["integrated_lufs"] = float(mi[-1])
        if mp:
            loud["true_peak_dbtp"] = float(mp[-1])
        if loud.get("integrated_lufs") is not None and abs(loud["integrated_lufs"] - LOUDNESS["I"]) > 1.5 \
                and loud["integrated_lufs"] > -60:
            probs.append("loudness %.1f LUFS (target %.1f)" % (loud["integrated_lufs"], LOUDNESS["I"]))
        if loud.get("true_peak_dbtp") is not None and loud["true_peak_dbtp"] > LOUDNESS["TP"] + 0.1:
            probs.append("true peak %.1f dBTP (ceiling %.1f)" % (loud["true_peak_dbtp"], LOUDNESS["TP"]))
    return {"ok": not probs, "problems": probs, "probe": pr, "loudness": loud}


def frame_at(path: str, frame: int, fps: Fraction, out_png: str) -> str:
    """Exact frame extraction (decode-accurate), used to test preview/export agreement at boundaries."""
    t = Fraction(frame) / fps
    media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-i", path, "-vf",
               "select=eq(n\\,%d)" % frame, "-fps_mode", "passthrough", "-frames:v", "1", out_png], 300)
    return out_png
