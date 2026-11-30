"""Silent test of choosing the local model: names, matching what was said, remembering the pick, switching,
and falling back when a model won't load. LM Studio is faked; nothing is loaded."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import tempfile
import threading
from types import SimpleNamespace

import local_models as lm
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


IDS = ["qwen/qwen3-vl-30b", "mradermacher/huihui-qwen3.6-35b-a3b-abliterated", "huihui-qwen3.6-35b-a3b-abliterated",
       "qwen/qwen3.6-35b-a3b", "qwen/qwen3.5-9b", "qwen/qwen3.8-27b", "qwen/qwen3-vl-8b"]
LM = [{"id": i, "type": "vlm", "state": "not-loaded"} for i in IDS] + [
    {"id": "supergemma4-26b-uncensored-v2", "type": "llm"}, {"id": "text-embedding-nomic", "type": "embeddings"}]

# 1. Names
for mid, want in [("qwen/qwen3-vl-30b", "Qwen3 VL 30B"), ("qwen/qwen3.6-35b-a3b", "Qwen3.6 35B"),
                  ("qwen/qwen3.5-9b", "Qwen3.5 9B"), ("huihui-qwen3.6-35b-a3b-abliterated", "Qwen3.6 35B (abliterated)")]:
    check(f"friendly {mid}", lm.friendly(mid) == want, lm.friendly(mid))
check("only vision models listed", lm.vision_models(LM) == IDS)
labels = lm.labels(IDS)
check("labels unique", len(set(labels.values())) == len(IDS), str(labels))

# 2. What was said -> which model
for said, want in [("Qwen 3.6", "qwen/qwen3.6-35b-a3b"), ("queen three point six", "qwen/qwen3.6-35b-a3b"),
                   ("Quinn 3.5", "qwen/qwen3.5-9b"), ("the 8B model", "qwen/qwen3-vl-8b"), ("eight b", "qwen/qwen3-vl-8b"),
                   ("VL thirty b", "qwen/qwen3-vl-30b"), ("twenty seven b", "qwen/qwen3.8-27b"), ("35b", "qwen/qwen3.6-35b-a3b"),
                   ("qwen three", None), ("job mode", None), ("the terminal", None), ("8b model to summarise this", None)]:
    check(f"match {said!r}", lm.match(said, IDS) == want, str(lm.match(said, IDS)))
check("cheap check skips plain requests", not lm.could_name_a_model("restarting it"))

# 3. Remembered between launches
lm.STATE = pathlib.Path(tempfile.mkdtemp()) / "state.json"
lm.STATE.write_text('{"voice": "bm_lewis"}', encoding="utf-8")
check("nothing saved yet", lm.saved() is None)
lm.save("qwen/qwen3-vl-8b")
check("saved", lm.saved() == "qwen/qwen3-vl-8b")
check("voice pick kept alongside", '"voice": "bm_lewis"' in lm.STATE.read_text(encoding="utf-8"))

# 4. Switching
c._lm_models = lambda: LM
said, panel = [], {}
app = c.Wingman.__new__(c.Wingman)
app.mode = c._modes.GENERAL
app.local_pick = None
app.claude_brain = SimpleNamespace(model="claude-opus-5-5")
app.claude = app.claude_brain
app.speaker = SimpleNamespace(say=said.append)
app.chat = SimpleNamespace(set_current_brain=lambda k: panel.__setitem__("brain", k),
                           set_current_local=lambda m: panel.__setitem__("local", m),
                           set_info=lambda t: panel.__setitem__("info", t))
app._show_cost = lambda: None
check("default is WINGMAN_MODEL", app.local_model == c.MODEL)
check("choices: publisher models first", [i for i, _ in app.local_choices()][:5] == ["qwen/qwen3-vl-30b", "qwen/qwen3-vl-8b", "qwen/qwen3.5-9b", "qwen/qwen3.6-35b-a3b", "qwen/qwen3.8-27b"], str(app.local_choices()))

loads = []
c.httpx.get = lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None)  # LM Studio is up
c.ensure_local_context = lambda on_loading=None, model=None: loads.append(model) or None
msg = app.pick_local_model("qwen/qwen3-vl-8b", spoken=True)
check("switched to it", app.claude is None and app.local_model == "qwen/qwen3-vl-8b" and loads[-1] == "qwen/qwen3-vl-8b", msg)
check("said so", said[-1] == "Okay, the local model, Qwen3 VL 8B from now on.", said[-1])
check("panel updated", panel.get("local") == "qwen/qwen3-vl-8b" and panel.get("brain") == "local", str(panel))
check("remembered", lm.saved() == "qwen/qwen3-vl-8b")
check("already using it", "already using" in app.pick_local_model("qwen/qwen3-vl-8b"))

# Won't load (too big): stays on the old one, reloads it, doesn't remember the failed pick
def fail_big(on_loading=None, model=None):
    loads.append(model)
    return f"couldn't load {model} with a 16384-token context: Failed to load model" if "27b" in model else None


c.ensure_local_context = fail_big
msg = app.pick_local_model("qwen/qwen3.8-27b", spoken=True)
check("load failure: back on the old model", app.local_model == "qwen/qwen3-vl-8b" and app.claude is None, msg)
check("old model reloaded", loads[-1] == "qwen/qwen3-vl-8b", str(loads[-2:]))
check("told why", any("couldn't load Qwen3.8 27B" in s for s in said) and "stayed on" in msg, str(said[-2:]))
check("failed pick not remembered", lm.saved() == "qwen/qwen3-vl-8b")

app.claude = app.claude_brain  # on Claude, picking a model that won't load leaves Claude in charge
msg = app.pick_local_model("qwen/qwen3.8-27b")
check("load failure from Claude: still Claude", app.claude is app.claude_brain and app.local_model == "qwen/qwen3-vl-8b", msg)

# A persona with its own model refuses
app.mode = SimpleNamespace(model="supergemma4-26b-uncensored-v2", persona="Nicole", name="Creative Studio", brain="local", private=True)
check("persona keeps its own model", "uses its own model" in app.pick_local_model("qwen/qwen3.5-9b"))
app.mode = c._modes.GENERAL

# 5. By voice and by Discord
c.ensure_local_context = lambda on_loading=None, model=None: None
for text, want in [("switch to qwen 3.6", "qwen/qwen3.6-35b-a3b"), ("use the 8b model", "qwen/qwen3-vl-8b"),
                   ("okay can you switch to queen three point five", "qwen/qwen3.5-9b"), ("load vl thirty b", "qwen/qwen3-vl-30b"),
                   ("switch to job mode", None), ("use the terminal", None), ("try restarting it", None),
                   ("switch to haiku", None)]:
    check(f"spoken {text!r}", app.named_local_model(text) == want, str(app.named_local_model(text)))

app.turn, app.history, app.generation = threading.Lock(), [], 0
reply = app.text_reply("switch to Qwen 3.6")
check("Discord: switches", app.local_model == "qwen/qwen3.6-35b-a3b" and reply == "Using Qwen3.6 35B now.", reply)
check("which model names it", app.brain_name() == "the local model, Qwen3.6 35B", app.brain_name())

print("\nall good" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
