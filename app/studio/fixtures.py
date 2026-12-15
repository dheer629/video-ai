"""Deterministic demo fixtures, generated locally with FFmpeg and Qt, so they are rights-cleared by construction:
- property: 8 mixed phone-style shots of a synthetic 2-bedroom apartment in Pune (landscape, portrait, a rotated
  phone clip, 25 fps, variable frame rate, HDR-tagged, no audio, a long Unicode file name) + music + brand logo
- retail: 5 shots of a synthetic ceramic mug + logo
Facts are synthetic and typed; missing fields (price, area, travel time, returns) are deliberately absent."""
from __future__ import annotations

import os
from typing import Any, Dict, List

from . import media, textcards

PROPERTY_SHOTS = [
    # file name, label, role, size, extra input args, extra output args, colour, audio
    ("01_balcony.mp4", "Balcony", "balcony_reveal", "1920x1080", [], [], "0x5DA9E9", "pink"),
    ("02_entrance_hdr_tag.mp4", "Entrance", "exterior", "1920x1080", [],
     ["-color_trc", "arib-std-b67", "-color_primaries", "bt2020",
      "-bsf:v", "h264_metadata=transfer_characteristics=18:colour_primaries=9"], "0xC9A227", "pink"),
    ("03_living_25fps.mp4", "Living room", "living", "1920x1080", [], ["-r", "25"], "0xE07A5F", "pink"),
    ("04_kitchen_phone_rotated.mp4", "Kitchen", "kitchen", "1920x1080", [], [], "0x81B29A", "pink"),
    ("05_bedroom1_vfr.mp4", "Bedroom 1", "bedrooms", "1080x1920", [], ["-fps_mode", "vfr"], "0x6D597A", "pink"),
    ("06_शयनकक्ष bedroom 2 – दृश्य (no audio).mp4", "Bedroom 2", "", "1080x1920", [], ["-an"], "0x355070", None),
    ("07_balcony_second_angle.mp4", "Balcony (second angle)", "balcony_2", "1920x1080", [], [], "0x3D5A80", "birds"),
    ("08_bathroom_portrait.mp4", "Bathroom", "", "1080x1920", [], [], "0x98C1D9", "pink"),
]
RETAIL_SHOTS = [
    ("r1_hero.mp4", "Mug hero", "hero", "1080x1920", "0xD08C60"),
    ("r2_demo_dishwasher.mp4", "Dishwasher demo", "demo", "1920x1080", "0x5B8E7D"),
    ("r3_detail_350ml.mp4", "Capacity detail", "detail", "1080x1920", "0xBC4749"),
    ("r4_offer.mp4", "Offer shelf", "offer", "1080x1080", "0x386641"),
    ("r5_table.mp4", "Table setting", "", "1920x1080", "0xF2E8CF"),
]

PROPERTY_FACTS: Dict[str, Any] = {
    "type": "property", "bedrooms": 2, "city": "Pune",
    "features": ["Balcony", "Separate kitchen"],
    "contact": {"cta": "Book a viewing", "route": "WhatsApp +91 90000 00000"},
    "room_map_confirmed": False, "bedroom_names": ["Bedroom 1", "Bedroom 2"],
    "currency": "INR", "price": None, "area": None, "travel_time": None, "returns": None,
    "synthetic": True,
}
RETAIL_FACTS: Dict[str, Any] = {
    "type": "product", "product": "Handmade ceramic mug",
    "benefits": ["Dishwasher safe", "Holds 350 ml"],
    "offer": {"text": "10% off", "valid_until": "31 Dec 2026"},
    "cta": "Order online", "contact": {"route": "kumbharceramics.example"}, "synthetic": True,
}
PROPERTY_BRAND = {"name": "Sahyadri Homes (demo)", "color": "#1F3A5F", "accent": "#F2A541"}
RETAIL_BRAND = {"name": "Kumbhar Ceramics (demo)", "color": "#5C2E1F", "accent": "#E4572E"}


def _clip(path: str, label: str, size: str, color: str, audio, dur: float = 6.0, pre=None, post=None) -> None:
    if os.path.exists(path):
        return
    w, h = size.split("x")
    vsrc = ("gradients=s=%s:d=%s:r=30:c0=%s:c1=0x101010:speed=0.02,drawgrid=w=iw/8:h=ih/8:t=2:c=white@0.15,"
            "drawtext=text='%s':fontsize=%d:fontcolor=white:x=(w-tw)/2:y=(h-th)/2:box=1:boxcolor=black@0.4:boxborderw=20,"
            "drawtext=text='synthetic demo footage':fontsize=%d:fontcolor=white@0.8:x=(w-tw)/2:y=h*0.62"
            % (size, dur, color, label.replace("'", ""), int(min(int(w), int(h)) / 10), int(min(int(w), int(h)) / 28)))
    args = [media.tool("ffmpeg"), "-v", "error", "-y"] + (pre or []) + ["-f", "lavfi", "-i", vsrc]
    if audio == "pink":
        args += ["-f", "lavfi", "-i", "anoisesrc=c=pink:a=0.04:d=%s:r=48000" % dur]
    elif audio == "birds":
        args += ["-f", "lavfi", "-i", "aevalsrc='0.08*sin(2*PI*(2200+400*sin(2*PI*7*t))*t)*gt(sin(2*PI*1.3*t),0.6)'"
                                      ":d=%s:s=48000" % dur]
    if "fps_mode" in " ".join(post or []):           # make the frame timing genuinely variable
        args += ["-vf", "setpts='N/(30*TB)+0.013*mod(N,4)/TB'"]
    args += ["-c:v", "libx264" if media.encoders().get("x264") else media.pick_encoder()[0], "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest"] + (post or []) + [path]
    media.run(args, 300)


def make_property(root: str) -> Dict[str, Any]:
    d = os.path.join(root, "property_pune")
    os.makedirs(d, exist_ok=True)
    files = []
    for name, label, role, size, pre, post, color, audio in PROPERTY_SHOTS:
        p = os.path.join(d, name)
        if "rotated" in name and not os.path.exists(p):
            # like a real phone: upright portrait scene, pixels stored sideways (1920x1080) + a display-rotation flag
            tmp, tmp2 = p + ".tmp.mp4", p + ".tmp2.mp4"
            _clip(tmp, label, "1080x1920", color, audio)
            media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-i", tmp, "-vf", "transpose=1", "-c:a", "copy",
                       "-metadata:s:v", "rotate=0", tmp2])
            media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-display_rotation", "90", "-i", tmp2, "-c", "copy", p])
            os.remove(tmp)
            os.remove(tmp2)
        else:
            _clip(p, label, size, color, audio, pre=pre, post=post)
        files.append({"path": p, "label": label, "role": role})
    music = os.path.join(d, "music_synthetic.wav")
    if not os.path.exists(music):
        media.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                   "aevalsrc='0.15*(sin(2*PI*220*t)+0.6*sin(2*PI*277.18*t)+0.5*sin(2*PI*329.63*t))"
                   "*(0.6+0.4*sin(2*PI*0.5*t))':d=34:s=48000", "-ac", "2", music])
    logo = os.path.join(d, "logo.png")
    textcards.render_text("Sahyadri Homes", {"size": 230, "fg": "#FFFFFF", "bg": "#F2A541FF", "pos": "center"},
                          900, 300, logo, guide="none")
    return {"dir": d, "files": files, "music": music, "logo": logo, "facts": dict(PROPERTY_FACTS),
            "brand": dict(PROPERTY_BRAND, logo=logo)}


def make_retail(root: str) -> Dict[str, Any]:
    d = os.path.join(root, "retail_mug")
    os.makedirs(d, exist_ok=True)
    files = []
    for name, label, role, size, color in RETAIL_SHOTS:
        p = os.path.join(d, name)
        _clip(p, label, size, color, "pink", dur=5.0)
        files.append({"path": p, "label": label, "role": role})
    logo = os.path.join(d, "logo.png")
    textcards.render_text("Kumbhar Ceramics", {"size": 210, "fg": "#FFFFFF", "bg": "#E4572EFF", "pos": "center"},
                          900, 300, logo, guide="none")
    return {"dir": d, "files": files, "music": None, "logo": logo, "facts": dict(RETAIL_FACTS),
            "brand": dict(RETAIL_BRAND, logo=logo)}


def load_into(lib, fx: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """Creates the brand + project, imports every file (referenced, not copied) and maps roles -> asset ids."""
    bid = lib.brand(fx["brand"]["name"], fx["brand"])
    pid = lib.project("%s demo" % kind.title(), kind, bid, fx["facts"])
    smap, assets = {}, []
    for f in fx["files"]:
        a = lib.import_file(pid, f["path"], label=f["label"])
        assets.append(a)
        if f["role"]:
            smap[f["role"]] = a["id"]
    music = lib.import_file(pid, fx["music"], label="Music") if fx.get("music") else None
    facts = dict(fx["facts"], scene_map=smap)
    lib.db.x("UPDATE projects SET facts=? WHERE id=?", (__import__("json").dumps(facts), pid))
    return {"project": pid, "brand": bid, "assets": assets, "music": music, "facts": facts}
