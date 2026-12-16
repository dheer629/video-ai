"""Footage analysis on the PC (OpenCV + NumPy, CPU): what an editor looks at before cutting.

Per clip, sampled at 4 fps on a 320-px proxy:
  sharpness (variance of the Laplacian), exposure, saturation, motion, camera shake (frame-to-frame global shift
  jitter), shot changes (histogram jumps), the subject position (spectral-residual saliency centroid, smoothed) and a
  small signature to spot near-duplicate views.
From that: the best window for any slot length, a smooth subject track for reframing, and a per-clip exposure
correction. Results are cached on the asset (analysis column)."""
from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import media

SAMPLE_FPS = 4.0
W = 320


def _frames(path: str, max_s: float = 600.0):
    """Yields RGB frames (H, W, 3) at SAMPLE_FPS, display-oriented (FFmpeg applies rotation metadata)."""
    pr = media.probe(path)
    dw, dh = pr.get("display_w") or 16, pr.get("display_h") or 9
    h = int(round(W * dh / dw / 2) * 2)
    import subprocess
    p = subprocess.Popen([media.tool("ffmpeg"), "-v", "error", "-t", str(max_s), "-i", path, "-vf",
                          "fps=%s,scale=%d:%d,format=rgb24" % (SAMPLE_FPS, W, h), "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=media.NOWIN)
    size = W * h * 3
    try:
        while True:
            b = p.stdout.read(size)
            if len(b) < size:
                break
            yield np.frombuffer(b, np.uint8).reshape(h, W, 3)
    finally:
        p.stdout.close()
        p.wait()


def _saliency_center(gray: np.ndarray) -> Tuple[float, float]:
    """Spectral-residual saliency (Hou & Zhang 2007) -> weighted centroid of the most salient 10 %, as 0..1."""
    import cv2
    small = cv2.resize(gray, (64, int(64 * gray.shape[0] / gray.shape[1]) or 1)).astype(np.float32)
    f = np.fft.fft2(small)
    logamp = np.log(np.abs(f) + 1e-6)
    phase = np.angle(f)
    resid = logamp - cv2.blur(logamp, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(resid + 1j * phase))) ** 2
    sal = cv2.GaussianBlur(sal, (9, 9), 2.5)
    thr = np.quantile(sal, 0.90)
    m = np.where(sal >= thr, sal, 0)
    s = m.sum()
    if s <= 0:
        return 0.5, 0.5
    ys, xs = np.mgrid[0:m.shape[0], 0:m.shape[1]]
    return float((m * xs).sum() / s / max(1, m.shape[1] - 1)), float((m * ys).sum() / s / max(1, m.shape[0] - 1))


def analyze(path: str) -> Dict[str, Any]:
    import cv2
    sharp, bright, sat, motion, shake, cx, cy, hist_d = [], [], [], [], [], [], [], []
    prev_g, prev_h, prev_f = None, None, None
    sig = None
    for fr in _frames(path):
        g = cv2.cvtColor(fr, cv2.COLOR_RGB2GRAY)
        hsv = cv2.cvtColor(fr, cv2.COLOR_RGB2HSV)
        sharp.append(float(cv2.Laplacian(g, cv2.CV_32F).var()))
        bright.append(float(g.mean() / 255.0))
        sat.append(float(hsv[..., 1].mean() / 255.0))
        x, y = _saliency_center(g)
        cx.append(0.65 * x + 0.35 * 0.5)          # centre bias: editors rarely frame a subject at the very edge
        cy.append(0.55 * y + 0.45 * 0.5)
        h = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        h = cv2.normalize(h, h).flatten()
        if prev_g is not None:
            motion.append(float(np.abs(g.astype(np.int16) - prev_g.astype(np.int16)).mean() / 255.0))
            (dx, dy), _ = cv2.phaseCorrelate(np.float32(prev_g), np.float32(g))
            shake.append(math.hypot(dx, dy))
            hist_d.append(float(cv2.compareHist(prev_h, h, cv2.HISTCMP_BHATTACHARYYA)))
        else:
            motion.append(0.0)
            shake.append(0.0)
            hist_d.append(0.0)
        prev_g, prev_h = g, h
        if sig is None or len(sharp) == 3:
            sig = cv2.resize(g, (8, 8), interpolation=cv2.INTER_AREA).astype(np.float32).flatten().tolist()
    n = len(sharp)
    if n == 0:
        return {"n": 0}
    # camera shake = jitter of the global shift around its own smooth path (a steady pan is not shake)
    sh = np.array(shake)
    jitter = np.abs(sh - np.convolve(sh, np.ones(5) / 5, mode="same")).tolist()
    # smooth subject track (no twitchy reframing): exponential smoothing both ways
    def smooth(v, a=0.25):
        v = np.array(v, dtype=np.float64)
        f = v.copy()
        for i in range(1, len(f)):
            f[i] = a * v[i] + (1 - a) * f[i - 1]
        for i in range(len(f) - 2, -1, -1):
            f[i] = a * f[i] + (1 - a) * f[i + 1]
        return np.clip(f, 0.15, 0.85).round(4).tolist()
    shots = [round(i / SAMPLE_FPS, 2) for i, d in enumerate(hist_d) if d > 0.45 and i > 0]
    return {"n": n, "fps": SAMPLE_FPS, "sharp": [round(x, 1) for x in sharp], "bright": [round(x, 3) for x in bright],
            "sat": [round(x, 3) for x in sat], "motion": [round(x, 4) for x in motion],
            "jitter": [round(x, 3) for x in jitter], "cx": smooth(cx), "cy": smooth(cy), "shots": shots,
            "sig": [round(x, 1) for x in sig or []]}


# --------------------------------------------------------------------------------------------- decisions
def _norm(v: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(v, 5), np.percentile(v, 95)
    return np.clip((v - lo) / (hi - lo + 1e-9), 0, 1)


def frame_scores(a: Dict[str, Any]) -> np.ndarray:
    """Per-sample usefulness 0..1: sharp, well exposed, steady, with some life (moderate motion)."""
    if not a.get("n"):
        return np.zeros(0)
    sharp = _norm(np.log1p(np.array(a["sharp"])))
    br = np.array(a["bright"])
    expo = 1 - np.clip(np.abs(br - 0.48) / 0.35, 0, 1)
    mot = np.array(a["motion"])
    life = 1 - np.clip(np.abs(mot - 0.025) / 0.05, 0, 1)
    shake = np.clip(np.array(a["jitter"]) / 3.0, 0, 1)
    return np.clip(0.45 * sharp + 0.25 * expo + 0.15 * life + 0.15 - 0.6 * shake, 0, 1)


def best_window(a: Dict[str, Any], seconds: float, duration: float) -> Tuple[float, float, str]:
    """(start, score, reason). Avoids windows that cross a shot change; ties go to the earlier start."""
    if not a.get("n") or duration <= seconds + 0.05:
        return 0.0, 0.5, "whole clip"
    s = frame_scores(a)
    k = max(1, int(round(seconds * SAMPLE_FPS)))
    last = int(max(0, (duration - seconds - 0.05) * SAMPLE_FPS))
    shots = [int(t * SAMPLE_FPS) for t in a.get("shots", [])]
    best, bi = -1.0, 0
    for i in range(0, min(last, len(s) - 1) + 1):
        w = s[i:i + k]
        if not len(w):
            break
        sc = float(w.mean()) - 0.4 * any(i < b < i + k for b in shots)
        if sc > best + 1e-6:
            best, bi = sc, i
    m = {"sharp": np.mean(a["sharp"][bi:bi + k]), "jit": np.mean(a["jitter"][bi:bi + k])}
    why = "sharpest steady %.1f s" % seconds + (" (some shake)" if m["jit"] > 1.5 else "")
    return round(bi / SAMPLE_FPS, 2), round(best, 3), why


def subject_keys(a: Dict[str, Any], start: float, seconds: float, step: float = 0.5) -> List[Dict[str, float]]:
    """Subject centre over the used window, relative seconds -> (x, y) in 0..1, for smooth reframing."""
    if not a.get("n"):
        return []
    out = []
    t = 0.0
    while t <= seconds + 1e-6:
        i = min(a["n"] - 1, int(round((start + t) * SAMPLE_FPS)))
        out.append({"t": round(t, 2), "x": a["cx"][i], "y": a["cy"][i]})
        t += step
    return out


def exposure_fix(a: Dict[str, Any], start: float, seconds: float, target: float = 0.48) -> Dict[str, float]:
    """Gentle brightness/gamma correction towards a common level, so cuts don't jump in exposure."""
    if not a.get("n"):
        return {}
    i, j = int(start * SAMPLE_FPS), int((start + seconds) * SAMPLE_FPS) + 1
    b = float(np.mean(a["bright"][i:j] or a["bright"]))
    gamma = float(np.clip(math.log(target) / math.log(max(0.05, min(0.95, b))), 0.8, 1.25))
    return {"gamma": round(1 / gamma if b < target else gamma, 3) if abs(b - target) > 0.05 else 1.0,
            "measured": round(b, 3)}


def similarity(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    """1.0 = same view. Uses the 8x8 signatures (normalized correlation)."""
    x, y = np.array(a.get("sig") or [0]), np.array(b.get("sig") or [0])
    if len(x) != len(y) or len(x) < 4:
        return 0.0
    x, y = x - x.mean(), y - y.mean()
    d = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.dot(x, y) / d) if d else 0.0


def beats(path: str, max_s: float = 300.0) -> Dict[str, Any]:
    """Beat times of a music file: onset envelope (spectral flux) + autocorrelation tempo (70-180 BPM) + phase."""
    import subprocess
    sr, hop = 11025, 256
    r = subprocess.run([media.tool("ffmpeg"), "-v", "error", "-t", str(max_s), "-i", path, "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, creationflags=media.NOWIN)
    x = np.frombuffer(r.stdout, np.float32)
    if len(x) < sr * 2:
        return {"bpm": 0, "beats": []}
    n = (len(x) - 1024) // hop
    win = np.hanning(1024).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, 1024)[::hop][:n] * win
    spec = np.abs(np.fft.rfft(frames, axis=1))
    flux = np.maximum(0, np.diff(np.log1p(spec), axis=0)).sum(axis=1)
    flux = (flux - flux.mean()) / (flux.std() + 1e-9)
    fr = sr / hop
    lags = np.arange(int(fr * 60 / 180), int(fr * 60 / 70) + 1)
    ac = np.array([np.dot(flux[:-l], flux[l:]) for l in lags])
    lag = int(lags[int(np.argmax(ac))])
    phase = int(np.argmax([flux[p::lag].sum() for p in range(lag)]))
    times = [round((phase + i * lag) / fr, 3) for i in range(int((len(flux) - phase) / lag) + 1)]
    return {"bpm": round(60 * fr / lag, 1), "beats": times}


def snap(t: float, beat_times: List[float], tol: float = 0.25) -> float:
    if not beat_times:
        return t
    b = min(beat_times, key=lambda x: abs(x - t))
    return b if abs(b - t) <= tol else t


def analyze_asset(lib, aid: int, force: bool = False) -> Dict[str, Any]:
    a = lib.asset(aid)
    if a.get("analysis") and not force:
        return json.loads(a["analysis"])
    if a["status"] != "ok":
        return {}
    res = analyze(a["path"]) if a["kind"] == "video" else beats(a["path"]) if a["kind"] == "audio" else {"n": 0}
    lib.db.x("UPDATE assets SET analysis=? WHERE id=?", (json.dumps(res), aid))
    return res
