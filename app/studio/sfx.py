"""Small sound-design library generated locally with FFmpeg (no third-party samples, so no licence questions):
a soft whoosh for transitions, a riser into the end card and a gentle hit for the logo."""
from __future__ import annotations

import os
from typing import Dict

from . import media

SOUNDS = {
    # name: (seconds, lavfi audio graph)
    "whoosh": (0.55, "anoisesrc=c=pink:r=48000:a=0.6:d=0.55,highpass=f=300,lowpass=f=6000,"
                     "afade=t=in:d=0.28:curve=exp,afade=t=out:st=0.28:d=0.27:curve=log,"
                     "aecho=0.6:0.3:30:0.2,volume=0.55"),
    "riser": (1.4, "anoisesrc=c=white:r=48000:a=0.3:d=1.4,bandpass=f=2500:w=1800,"
                   "afade=t=in:d=1.3:curve=exp,afade=t=out:st=1.3:d=0.1,volume=0.4"),
    "hit": (0.9, "sine=f=55:r=48000:d=0.9,afade=t=out:st=0.05:d=0.85:curve=exp,volume=1.6"),
}


def ensure(cache_dir: str) -> Dict[str, str]:
    d = os.path.join(cache_dir, "sfx")
    os.makedirs(d, exist_ok=True)
    out = {}
    for name, (secs, graph) in SOUNDS.items():
        p = os.path.join(d, "%s.wav" % name)
        if not os.path.exists(p):
            media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", graph, "-ac", "2", "-t",
                       str(secs), p + ".tmp.wav"])
            os.replace(p + ".tmp.wav", p)
        out[name] = p
    return out
