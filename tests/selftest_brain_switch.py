"""Silent test of switching models on the fly: voice commands, the switch itself, and the chat
panel's model buttons. No API calls; LM Studio is faked."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
for k in ("WINGMAN_WATCH_MODEL", "WINGMAN_NOTE_MODEL"):
    os.environ.pop(k, None)
from types import SimpleNamespace

import wingman as c
from claude_brain import ClaudeBrain
from costs import Ledger

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. Voice commands
def heard(text):
    m = c.MODEL_RE.fullmatch(text.lower().strip(" .!?,"))
    return m and (m.group("a") or m.group("b")).lower()


for said, want in [("Switch to Haiku.", "haiku"), ("use the local model", "local"), ("Okay, go back to Opus", "opus"),
                   ("can you switch over to sonnet please", "sonnet"), ("change to the local brain", "local"),
                   ("switch to hi-ku", "hi-ku"), ("Use Sonnet instead.", "sonnet"),
                   ("Switch to HaCUE!", "hacue"), ("switch to hi coo", "hi coo")]:
    check(f"voice: {said!r}", heard(said) == want, str(heard(said)))
for said in ["Should I use Opus for this?", "switch to local mode", "use haiku to summarise this file",
             "how do I switch to the Sonnet tier in the portal"]:
    check(f"not a switch: {said!r}", not heard(said))
check("which model", bool(c.WHICH_MODEL_RE.search("what model are you using")))
for said in ["show me the chat panel", "open the panel", "OK, I don't see the chat window", "where's the chat box"]:
    check(f"panel: {said!r}", bool(c.PANEL_RE.search(said)))
check("not the panel: 'open the storage account panel'", not c.PANEL_RE.search("open the storage account blade"))

# 2. Switching
said, shown = [], {}
app = c.Wingman.__new__(c.Wingman)  # no mic, voice or models: just the switching logic
app.claude_brain = ClaudeBrain(model="claude-opus-5-5")
app.claude = app.claude_brain
app.ledger = Ledger(csv_path=None)
app.speaker = SimpleNamespace(say=said.append)
app.chat = SimpleNamespace(set_current_brain=lambda k: shown.__setitem__("current", k),
                           set_info=lambda t: shown.__setitem__("info", t), set_spend=lambda t: None)

check("choices", [k for k, *_ in app.brain_choices()] == ["opus", "sonnet", "haiku", "local"], str(app.brain_choices()))
check("starts on opus", app.brain_key() == "opus" and app.brain_name() == "Opus 5.5", app.brain_name())
app.set_brain("haiku", spoken=True)
b = app.claude_brain
check("haiku for conversation, checks and notes", (b.model, b.watch_model, b.note_model) == ("claude-haiku-5-5",) * 3)
check("said so, panel updated", said[-1] == "Okay, Haiku 5.5 from now on." and shown["current"] == "haiku", str(said))

c.httpx.get = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))  # LM Studio not running
app.set_brain("local", spoken=True)
check("local refused when LM Studio is down", app.claude is b and "isn't running" in said[-1] and shown["current"] == "haiku", said[-1])
c.httpx.get = lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None)  # now it is
app.set_brain("local")
check("local when LM Studio is up", app.claude is None and app.brain_key() == "local" and shown["current"] == "local")
check("local name", app.brain_name().startswith("the local model"), app.brain_name())
app.set_brain("opus")
check("back to Claude", app.claude is b and b.model == "claude-opus-5-5" and app.brain_key() == "opus")

app.claude_brain = app.claude = None
app.set_brain("sonnet", spoken=True)
check("no API key: Claude choices refused", "API key" in said[-1] and app.claude is None)
check("no API key: buttons greyed", [a for *_, a in app.brain_choices()] == [False, False, False, True])

# 3. An explicitly set watch model stays put when you switch
import claude_brain
claude_brain.WATCH_FIXED = True
b2 = ClaudeBrain(model="claude-opus-5-5", watch_model="claude-haiku-5-5")
b2.set_model("claude-sonnet-5-5")
check("WINGMAN_WATCH_MODEL survives a switch", (b2.model, b2.watch_model) == ("claude-sonnet-5-5", "claude-haiku-5-5"))

# 4. The panel's buttons (real Tk window, kept hidden)
import time
import chat_panel

panel = chat_panel.ChatPanel()
picked = []
panel.set_brains([("opus", "Opus", True), ("haiku", "Haiku", True), ("local", "Local", False)], "opus", picked.append)
panel.set_info("$0.12 this session")
time.sleep(0.4)
btn = panel.brain_buttons
check("panel has the buttons", list(btn) == ["opus", "haiku", "local"])
check("current one highlighted", btn["opus"].cget("bg") == chat_panel.ACCENT and btn["haiku"].cget("bg") == chat_panel.CODE_BG)
panel.q.put(("current", "haiku")); time.sleep(0.3)
check("highlight moves", btn["haiku"].cget("bg") == chat_panel.ACCENT and btn["opus"].cget("bg") == chat_panel.CODE_BG)
panel.reveal(); time.sleep(0.5)  # Tk only delivers clicks to a window that's showing
for key in ("haiku", "local"):
    panel.root.after(0, lambda k=key: btn[k].event_generate("<Button-1>", x=5, y=5))
time.sleep(0.5)
panel.root.after(0, panel._hide)
check("clicks call back; unavailable ones don't", picked == ["haiku"], str(picked))
check("cost shown", panel.info.cget("text") == "$0.12 this session")

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
