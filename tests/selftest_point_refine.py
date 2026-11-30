"""Silent test of the zoomed-in second look before pointing (pointing.py): the crop, mapping the answer back
onto the screen, reading replies, and which brains use it. No API calls; the model is faked."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import base64
import io
import threading
from types import SimpleNamespace

from PIL import Image

import pointing as p
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. Reading the model's answer
for text, want in [("812,233", (812, 233)), ("x=40.5, y=7", (40.5, 7)), ("(100, 200)", (100, 200)),
                   ("320 240", (320, 240)), ("NONE", None), ("It isn't there, none.", None), ("", None),
                   ("somewhere left", None)]:
    check(f"parse {text!r}", p.parse_xy(text) == want, str(p.parse_xy(text)))

for text, want in [('```json\n[{"bbox_2d": [394, 234, 484, 292], "label": "Create"}]\n```', (439, 263)),
                   ("bbox_2d: [0,0,10,20]", (5, 10)), ("I can't see it", None), ("", None)]:
    check(f"box centre {text[:30]!r}", p.parse_box_centre(text) == want, str(p.parse_box_centre(text)))

# 2. Crop and map back. A 2560x1440 monitor at desktop position (1920, 0), i.e. a second screen.
full = Image.new("RGB", (2560, 1440), "white")
shot = c.Shot(1920, 0, 2560, 1440, 1440, 810, full)
asked = []


def fake(answer):
    def locate(b64, w, h, label):
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        asked.append((img.size, w, h, label))
        return answer
    return locate


# First guess at screen (1920+1000, 700); crop is 640x480 centred there -> crop origin (680, 460) in the image.
got = p.refine_point(shot, 2920, 700, "Create", fake((320, 240)))
check("crop is 640x480 and the size is in the prompt", asked[-1][:3] == ((640, 480), 640, 480), str(asked[-1]))
check("centre of crop maps back to the guess", got == (2920, 700), str(got))
got = p.refine_point(shot, 2920, 700, "Create", fake((10, 20)))
check("answer maps into screen coordinates", got == (1920 + 680 + 10, 460 + 20), str(got))
got = p.refine_point(shot, 1925, 5, "Menu", fake((0, 0)))
check("near the corner: crop stays on the screen", got == (1920, 0), str(got))
got = p.refine_point(shot, 1920 + 2555, 1435, "Save", fake((639, 479)))
check("far corner too", got == (1920 + 2559, 1439), str(got))
check("NONE keeps the first guess", p.refine_point(shot, 2920, 700, "Create", fake(None)) is None)
check("answer outside the crop is ignored", p.refine_point(shot, 2920, 700, "Create", fake((900, 50))) is None)
n = len(asked)
check("vague label: no second look", p.refine_point(shot, 2920, 700, "it", fake((1, 1))) is None and len(asked) == n)
check("no full-size copy: no second look", p.refine_point(c.Shot(0, 0, 10, 10, 10, 10), 5, 5, "X", fake((1, 1))) is None)

# 3. Which brains take the second look
app = c.Wingman.__new__(c.Wingman)
app.mode = c._modes.GENERAL
app.claude = SimpleNamespace(model="claude-haiku-5-5", locate="haiku-locate")
check("Haiku: yes", app._locator(local=False) == "haiku-locate")
app.claude = SimpleNamespace(model="claude-opus-5-5", locate="opus-locate")
check("Opus: no (precise enough)", app._locator(local=False) is None)
c.POINT_REFINE = "on"
check("Opus with WINGMAN_POINT_REFINE=on: yes", app._locator(local=False) == "opus-locate")
c.POINT_REFINE = "off"
app.claude = SimpleNamespace(model="claude-haiku-5-5", locate="haiku-locate")
check("WINGMAN_POINT_REFINE=off: never", app._locator(local=False) is None)
c.POINT_REFINE = "auto"
c.local_vision = lambda model: True
check("local vision model: yes", app._locator(local=True) == app._locate_local)
c.local_vision = lambda model: False
check("local text-only model: no", app._locator(local=True) is None)

# 4. point_at: rings the refined spot, in the background; drops it if they've moved on
rings = []
app.generation, app.chat = 1, SimpleNamespace(point=lambda x, y, label: rings.append((x, y, label)))
app.claude = SimpleNamespace(model="claude-haiku-5-5", locate=fake((10, 20)))
c.SHOTS.clear()
c.SHOTS["IMG"] = shot
done = threading.Event()
orig = app._refine_and_ring
app._refine_and_ring = lambda *a: (orig(*a), done.set())
app.point_at((1000 * 1440 / 2560, 700 * 810 / 1440, "Create"), "IMG", gen=1, normalized=False)
done.wait(3)
check("rang the refined spot", rings == [(1920 + 680 + 10, 460 + 20, "Create")], str(rings))
done.clear()
app.claude = SimpleNamespace(model="claude-haiku-5-5", locate=lambda *a: (app.__setattr__("generation", 2), None)[1])
app.point_at((500, 400, "Save"), "IMG", gen=1, normalized=False)
done.wait(3)
check("interrupted while looking: no ring", len(rings) == 1, str(rings))
app.generation = 2
app.claude = SimpleNamespace(model="claude-opus-5-5")
app.point_at((720, 405, "Tags"), "IMG", gen=2, normalized=False)
check("Opus: rings straight away", rings[-1] == (1920 + 1280, 720, "Tags"), str(rings[-1]))

print("\nall good" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
