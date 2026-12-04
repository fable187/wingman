"""Silent test of swapping voices on the fly: voice commands, the switch itself (with the real Kokoro
voices file, nothing played), keeping the choice for next launch, and the chat panel's Voice picker.
Writes a screenshot of the open picker to the scratch file given as argv[1], if any."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import tempfile
import time
from types import SimpleNamespace

import voices

voices.STATE = pathlib.Path(tempfile.mkdtemp()) / "wingman-state.json"  # never touch the real one
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. Voice commands
def heard(text):
    m = c.VOICE_RE.fullmatch(text.lower().strip(" .!?,"))
    return m and (m.group("a") or m.group("b") or m.group("c"))


for said, want in [("Change your voice to Emma.", "emma"), ("switch voice to lewis", "lewis"),
                   ("Okay, switch to the Bella voice", "bella"), ("use George's voice", "george"),
                   ("can you change the voice to Michael please", "michael"), ("Try the Fable voice.", "fable"),
                   ("go back to Lewis's voice", "lewis")]:
    check(f"voice: {said!r}", heard(said) == want, str(heard(said)))
for said in ["Switch to Haiku.", "how do I change the voice on my Alexa", "use the voice recorder app",
             "change your voice to sound happier when you explain things"]:
    check(f"not a voice switch: {said!r}", not heard(said))
for said in ["what voice is this", "which voice are you using", "what voices do you have"]:
    check(f"which voice: {said!r}", bool(c.WHICH_VOICE_RE.search(said)))
check("a voice switch isn't a model switch", not c.MODEL_RE.fullmatch("switch to the bella voice"))

# 2. Names
check("by name", voices.by_name("Lewis") == "bm_lewis" and voices.by_name("bf_emma") == "bf_emma" and voices.by_name("bob") is None)
check("labels", voices.label("am_michael") == "Michael" and voices.label("af_heart+af_bella") == "Custom")

# 3. The switch, with the real voices file
spk = c.Speaker.__new__(c.Speaker)  # skip the onnx model load: only the voice table is needed
from kokoro_onnx import Kokoro
import numpy as np

kok = Kokoro.__new__(Kokoro)
kok.voices = np.load(str(c.HERE / "models" / "voices-v1.0.bin"))
spk.tts = kok
spk.set_voice("bm_lewis")
check("British voice, British accent", spk.style == ("bm_lewis", "en-gb") and spk.voice_spec == "bm_lewis")
spk.set_voice("af_heart*0.7+af_bella*0.3")
check("blend still works", spk.style[1] == "en-us" and not isinstance(spk.style[0], str))
try:
    spk.set_voice("zz_nobody")
    check("unknown voice refused", False)
except Exception:
    check("unknown voice refused, old one kept", spk.voice_spec == "af_heart*0.7+af_bella*0.3")

said, shown = [], {}
spk.say = said.append
app = c.Wingman.__new__(c.Wingman)
app.speaker = spk
app.chat = SimpleNamespace(set_current_voice=lambda k: shown.__setitem__("voice", k))
app.set_voice("bf_emma")
check("switched, introduced itself, panel updated",
      spk.style == ("bf_emma", "en-gb") and said[-1].startswith("Hi, I'm Emma") and shown["voice"] == "bf_emma", str(said))
check("kept for next launch", voices.saved() == "bf_emma")
app.set_voice("bf_emma")
check("same voice again: just says so", said[-1] == "This is already Emma.")

# 4. Next launch picks up the saved voice (Speaker.__init__ with the onnx model faked)
c_kokoro = sys.modules["kokoro_onnx"].Kokoro
sys.modules["kokoro_onnx"].Kokoro = lambda *a: kok
try:
    check("next launch uses the saved voice", c.Speaker().voice_spec == "bf_emma")
finally:
    sys.modules["kokoro_onnx"].Kokoro = c_kokoro

# 5. The panel's Voice picker (real Tk window)
import chat_panel

panel = chat_panel.ChatPanel()
picked = []
panel.set_brains([("opus", "Opus", True), ("haiku", "Haiku", True), ("local", "Local", True)], "opus", lambda k: None)
panel.set_voices([(v, voices.label(v), a) for v, (a, _) in voices.VOICES.items()], "bm_lewis", picked.append)
panel.show("az group create --name rg-demo --location eastus", copy=False)
time.sleep(0.5)
check("toggle shows the current voice", panel.voice_toggle.cget("text") == "Lewis ▾", panel.voice_toggle.cget("text"))
check("all voices listed", len(panel.voice_buttons) == len(voices.VOICES))
check("current one highlighted", panel.voice_buttons["bm_lewis"].cget("bg") == chat_panel.ACCENT)
panel.root.after(0, lambda: panel.voice_toggle.event_generate("<Button-1>", x=5, y=5))
time.sleep(0.5)
check("click opens the grid, arrow flips", panel.voice_grid.winfo_ismapped() and panel.voice_toggle.cget("text") == "Lewis ▴",
      panel.voice_toggle.cget("text"))
if len(sys.argv) > 1:
    import mss, mss.tools

    r = panel.root
    box = {"left": r.winfo_rootx(), "top": r.winfo_rooty(), "width": r.winfo_width(), "height": r.winfo_height()}
    with mss.mss() as s:
        g = s.grab(box)
        mss.tools.to_png(g.rgb, g.size, output=sys.argv[1])
panel.root.after(0, lambda: panel.voice_buttons["am_michael"].event_generate("<Button-1>", x=5, y=5))
time.sleep(0.5)
check("pick calls back and closes the grid", picked == ["am_michael"] and not panel.voice_grid.winfo_ismapped(), str(picked))
panel.set_current_voice("am_michael"); time.sleep(0.3)
check("highlight moves", panel.voice_buttons["am_michael"].cget("bg") == chat_panel.ACCENT
      and panel.voice_buttons["bm_lewis"].cget("bg") == chat_panel.CODE_BG and panel.voice_toggle.cget("text") == "Michael ▾")
panel.root.after(0, panel._hide)

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
