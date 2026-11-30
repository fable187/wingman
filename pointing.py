"""Pointing at things on screen: a zoomed-in second look before the ring appears.

Haiku and small local models find the right thing on a downscaled screenshot but land a little off it. A sharp,
full-size crop around their first guess, sent back to the same model, pins it down. Anthropic's vision docs
suggest exactly this for small targets. Used by wingman.py (point_at) and claude_brain.py (locate).
"""

from __future__ import annotations

import base64
import io
import re

CROP_W, CROP_H = 640, 480  # the zoomed-in look, in real screen pixels: about 400 image tokens
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
REFINE_TEXT = ('This is a close-up of part of a computer screen, {w} by {h} pixels. Find "{label}" in it. Reply with '
               "only the position of its centre as x,y {scale}, or NONE if it isn't in this picture.")
REFINE_PIXELS = "in pixels of this image (0,0 is the top left corner)"


def parse_xy(text: str) -> tuple[float, float] | None:
    """The first "x,y" in a reply, or None for NONE or nothing usable."""
    if not text or "NONE" in text.upper():
        return None
    nums = _NUM_RE.findall(text)  # "812,233", "(812, 233)", "x=812, y=233" all work
    return (float(nums[0]), float(nums[1])) if len(nums) >= 2 else None


# Qwen-VL models answer a plain "where is it?" with the middle of the picture (500,500); asked in the
# format they were trained on, they give an accurate box. Coordinates are 0-1000 across the image.
REFINE_QWEN = 'Locate "{label}" in this image and output its bbox_2d coordinates in JSON format.'
_BOX_RE = re.compile(r'"?bbox_2d"?\s*:\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]')


def parse_box_centre(text: str) -> tuple[float, float] | None:
    """Centre of the first bbox_2d [x1, y1, x2, y2] in a Qwen-VL reply, or None."""
    m = _BOX_RE.search(text or "")
    if not m:
        return None
    x1, y1, x2, y2 = (float(v) for v in m.groups())
    return (x1 + x2) / 2, (y1 + y2) / 2


def refine_point(shot, sx: int, sy: int, label: str, locate) -> tuple[int, int] | None:
    """`shot` is a wingman.Shot. Take a sharp close-up around a first guess (screen point sx, sy) and ask again where `label` is.
    `locate(jpeg_b64, w, h, label)` returns its position in the crop's pixels, or None. Returns the
    refined screen point, or None to keep the first guess."""
    full = shot.full
    if full is None or not label or label.lower() in ("it", "here", "this"):
        return None
    w, h = min(CROP_W, full.width), min(CROP_H, full.height)
    # Centre the crop on the guess, kept inside the screen.
    x0 = min(max(sx - shot.left - w // 2, 0), full.width - w)
    y0 = min(max(sy - shot.top - h // 2, 0), full.height - h)
    buf = io.BytesIO()
    full.crop((x0, y0, x0 + w, y0 + h)).save(buf, "JPEG", quality=90)
    found = locate(base64.b64encode(buf.getvalue()).decode(), w, h, label)
    if not found:
        return None
    x, y = found
    if not (-4 <= x <= w + 4 and -4 <= y <= h + 4):
        return None  # outside the crop: a confused answer, keep the first guess
    return shot.left + x0 + round(min(max(x, 0), w - 1)), shot.top + y0 + round(min(max(y, 0), h - 1))
