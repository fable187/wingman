"""Silent test of pointing: <point> tags split out of streamed replies, mapped from the screenshot to
the real screen, kept out of speech, and noted in history. No API calls, nothing drawn on screen
(tools/point_check.py does that)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"

import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def run(chunks, ret="RAW"):
    def gen():
        yield from chunks
        return ret
    points, spoken = [], []
    g = c.split_points(gen(), points.append)
    try:
        while True:
            spoken.append(next(g))
    except StopIteration as e:
        result = e.value
    return "".join(spoken), points, result


# 1. Parsing
check("parse", c.parse_point('<point x="812" y="440">Save</point>') == (812.0, 440.0, "Save"))
check("parse: y first, single quotes, extra attrs", c.parse_point("<point y='40' id=1 x='7.5'>the  gear\n icon</point>") == (7.5, 40.0, "the gear icon"))
check("parse: missing y", c.parse_point('<point x="1">x</point>') is None)
# Qwen 3.5 variants
check("parse: bare pair", c.parse_point("<point>984 979</point>") == (984.0, 979.0, ""))
check("parse: bare pair with comma", c.parse_point("<point>986,971</point>") == (986.0, 971.0, ""))
check("parse: pair, stray quote, then label", c.parse_point('<point>412, 976">Search</point>') == (412.0, 976.0, "Search"),
      str(c.parse_point('<point>412, 976">Search</point>')))
check("parse: pair then label", c.parse_point("<point>412 976 Search box</point>") == (412.0, 976.0, "Search box"))
check("parse: names dropped in the tag", c.parse_point("<point 980 94>Save</point>") == (980.0, 94.0, "Save"))
check("parse: one number is not a point", c.parse_point("<point>412 Search</point>") is None)
check("parse: words first is not a point", c.parse_point("<point>the 2 tabs</point>") is None)
check("parse: numbers running into text", c.parse_point("<point>412 976px</point>") is None)

# 2. Splitting a stream, tags cut at awkward places
text, pts, ret = run(["Click the Save button, bottom right <po", 'int x="1300" ', 'y="790">Save</poi', "nt>. Then wait."])
check("tag split across chunks", pts == [(1300.0, 790.0, "Save")] and "point" not in text and "Then wait." in text, f"{text!r} {pts}")
check("return value passes through", ret == "RAW")
text, pts, _ = run(["Two things: <point x='1' y='2'>A</point> and <point x='3' y='4'>B</point> done"])
check("two points", [p[2] for p in pts] == ["A", "B"] and text == "Two things:  and  done", repr(text))
text, pts, _ = run(["Use x < y and <b>bold</b>, a <point", "y> word"])
check("look-alikes are left alone", text == "Use x < y and <b>bold</b>, a <pointy> word" and not pts, repr(text))
text, pts, _ = run(["Almost done <point x='1' y='2'>cut off"])
check("unfinished tag at the end isn't spoken", text == "Almost done " and not pts, repr(text))
text, pts, _ = run(["Click it <point x=1 y=2>" + "z" * 500])
check("a runaway non-tag is spoken, not swallowed", "zzz" in text and not pts)

# 3. Mapping to the real screen: a 2560x1440 monitor at x=-2560 sent as a 1440x810 image
shot = c.Shot(left=-2560, top=0, width=2560, height=1440, img_w=1440, img_h=810)
check("pixels map back", shot.to_screen(720, 405) == (-1280, 720), str(shot.to_screen(720, 405)))
check("0-1000 scale maps back", shot.to_screen(500, 500, normalized=True) == (-1280, 720))
sx, sy = shot.to_screen(5000, -20)
check("off-image clamps to the monitor", -10 < sx < 0 and sy == 0, f"{sx},{sy}")

# 4. Speech and history
check("never spoken", c.clean_for_speech('Click Save <point x="1" y="2">Save</point>.') == "Click Save .")
check("history notes it", c.history_text('Click Save <point x="1" y="2">Save</point>.') == "Click Save [pointed at: Save] .")

# 5. Wingman.point_at: maps via the screenshot it answered about, and only for the current reply
img = "fake-b64"
c.SHOTS[img] = c.Shot(0, 0, 2560, 1440, 1440, 810)
drawn = []
app = c.Wingman.__new__(c.Wingman)  # no mic, voice or models: just the pointing logic
from types import SimpleNamespace
app.generation, app.claude = 3, object()
app.chat = SimpleNamespace(point=lambda x, y, l: drawn.append((x, y, l)))
app.point_at((1350, 800, "Save"), img, 3)
check("Claude point drawn at real pixels", drawn == [(2400, 1422, "Save")], str(drawn))
app.point_at((1, 1, "old"), img, 2)
check("a stale reply's point is ignored", len(drawn) == 1)
app.skip_history = True
app.point_at((1, 1, "repeat"), img, 3)
check("a dropped repeat doesn't point", len(drawn) == 1)
app.skip_history = False
app.claude = None
app.point_at((500, 500, "local"), img, 3)
check("local model's 0-1000 point", drawn[-1] == (1280, 720, "local"), str(drawn[-1]))
check("unknown screenshot is ignored", (app.point_at((1, 1, "x"), "other", 3), len(drawn))[1] == 2)

# 6. Prompts mention it when on
from claude_brain import ClaudeBrain
os.environ.setdefault("ANTHROPIC_API_KEY", "unused")
sp = ClaudeBrain().system_prompt("<done>")[0]["text"]
check("Claude prompt explains pointing", "<point x=" in sp)
check("local prompt explains pointing", "<point x=" in c.SYSTEM_PROMPT.format(today="t", done="d", name="n", memory="",
                                                                            pointing=c.LOCAL_POINTING))

# 6. A local model that copies history's [pointed at: X] instead of pointing
check("the copied marker isn't spoken", c.clean_for_speech("Click it: [pointed at: start] .") == "Click it: .",
      c.clean_for_speech("Click it: [pointed at: start] ."))
check("local prompt says the marker draws nothing", "[pointed at: label]" in c.LOCAL_POINTING
      and "draws nothing" in c.LOCAL_POINTING)
rang = []
app2 = c.Wingman.__new__(c.Wingman)
app2.point_at = lambda p, image, gen, normalized=None: rang.append((p, image, gen, normalized))
app2.point_by_label("Click that start file in Explorer: [pointed at: start] .", img, 7)
check("a copied marker becomes a point to find by name", rang == [((None, None, "start"), img, 7, True)], str(rang))
rang.clear()
app2.point_by_label("No marker here.", img, 7)
app2.point_by_label("Over there [pointed at: it]", img, 7)
check("no marker, or a vague one: nothing", not rang, str(rang))

# 7. Local models: find the thing by name on the whole screenshot, then the close-up
c.SHOTS["by-name"] = c.Shot(0, 0, 2560, 1440, 1440, 810)  # no full-size copy, so no close-up: rings the found spot
rings, asked = [], []
app3 = c.Wingman.__new__(c.Wingman)
app3.generation = 5
app3.chat = SimpleNamespace(point=lambda x, y, l: rings.append((x, y, l)))
found = [(73.0, 484.0)]
app3._locate_local = lambda b64, w, h, label: (asked.append((b64, w, h, label)), found[0])[1]
app3._refine_and_ring(c.SHOTS["by-name"], 300, 1300, "start.bat", None, 5, by_name="by-name")
check("asks for it by name on the whole screenshot", asked == [("by-name", 1440, 810, "start.bat")], str(asked))
check("and rings that, not the model's guess", rings == [(130, 860, "start.bat")], str(rings))
found[0] = None
app3._refine_and_ring(c.SHOTS["by-name"], 300, 1300, "start.bat", None, 5, by_name="by-name")
check("not found by name: the model's guess", rings[-1] == (300, 1300, "start.bat"), str(rings[-1]))
n = len(rings)
app3._refine_and_ring(c.SHOTS["by-name"], None, None, "start.bat", None, 5, by_name="by-name")
check("no guess and not found: no ring", len(rings) == n)
found[0] = (73.0, 484.0)
app3.generation = 6
app3._refine_and_ring(c.SHOTS["by-name"], 300, 1300, "start.bat", None, 5, by_name="by-name")
check("moved on meanwhile: no ring", len(rings) == n)
check("vague labels aren't looked for", not c.named("it") and not c.named("") and c.named("Save"))

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
