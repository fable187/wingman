"""Silent test of personas (modes with their own voice): Lewis (Cloud Coach) and Nicole (private
Creative Studio). Checks the walls between them: separate MemForge namespaces, no shared conversation,
Nicole never reaching Claude (replies or notes), no me.md or build tool for her, and switching by
voice, by name and from the chat panel. Claude, LM Studio and MemForge are all faked."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import tempfile
import threading
from types import SimpleNamespace

import voices

voices.STATE = pathlib.Path(tempfile.mkdtemp()) / "wingman-state.json"
import memory as mem
import modes
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. The mode files
ms = modes.load_modes()
lewis, nicole = ms["azure"], ms["nicole"]
check("Lewis: Cloud Coach, his voice, Claude allowed, main notes",
      (lewis.persona, lewis.title, lewis.voice, lewis.brain, lewis.memory, lewis.private) == ("Lewis", "Cloud Coach", "bm_lewis", "", "", False))
check("Nicole: private, local only, own notes, own model",
      (nicole.persona, nicole.voice, nicole.brain, nicole.memory, nicole.private, nicole.model)
      == ("Nicole", "af_nicole", "local", "nicole", True, "supergemma4-26b-uncensored-v2"))
check("'switch to aws mode' finds Lewis", modes.find(ms, "aws") is lewis and modes.find(ms, "the azure") is lewis)
check("namespaces differ", mem.namespace_for(lewis.memory) != mem.namespace_for(nicole.memory))
modes.about_me = lambda: "I am Padraic and I work on the Contoso Azure app."
lb, nb = modes.prompt_block(lewis, ms), modes.prompt_block(nicole, ms)
check("Lewis's prompt: his name, me.md, other modes, but no Nicole",
      "go by Lewis" in lb and "Contoso" in lb and "Job" in lb and "Creative Studio" not in lb and "Nicole" not in lb, lb[:300])
check("Nicole's prompt: only her own instructions", nb == nicole.body and "Contoso" not in nb and "Cloud" not in nb)

# 2. Saying a name
def said_name(text):
    m = c.PERSONA_RE.fullmatch(text.lower().strip(" .!?,"))
    return m and m.group("name")


for s, want in [("Switch to Nicole.", "nicole"), ("let me talk to Lewis", "lewis"), ("Okay, bring in Nicole", "nicole"),
                ("can you switch back to lewis please", "lewis"), ("I want to talk to Nicole", "nicole")]:
    check(f"persona: {s!r}", said_name(s) == want, str(said_name(s)))
for s in ["Nicole", "what's Nicole's last name in the story", "switch to the bella voice"]:
    check(f"not a persona call: {s!r}", said_name(s) in (None, False) or s.endswith("voice"), str(said_name(s)))

# 3. Switching, with everything faked
said, shown, loads, claude_notes, local_calls, saved = [], {}, [], [], [], []
spk = SimpleNamespace(say=said.append, voice_spec="bm_lewis", speaking=False)
spk.set_voice = lambda v: setattr(spk, "voice_spec", v)
c.ensure_local_context = lambda on_loading=None, model=None: loads.append(model)
from claude_brain import ClaudeBrain

app = c.Wingman.__new__(c.Wingman)
app.modes, app.mode = ms, lewis
app.speaker = spk
app.claude_brain = ClaudeBrain(model="claude-opus-5-5")
app.claude_brain.write_note = lambda p: claude_notes.append(p) or "a Claude note"
app.claude = app.claude_brain
app.brain_before = None
app.ledger = None
app.builder = SimpleNamespace(job=None)  # Claude Code builds are on
app.history = [{"role": "user", "content": "Lewis knows: the Contoso storage account is stcontoso01"}]
app.memory_text, app.last_note = "", ""
app.saving, app.transcript, app.transcript_started = threading.Lock(), [], 0
app.chat = SimpleNamespace(set_current_brain=lambda k: shown.__setitem__("brain", k), set_info=lambda t: None,
                           set_current_voice=lambda v: shown.__setitem__("voice", v))
notes_by_ns = {mem.namespace_for(""): ["Contoso storage account stcontoso01 in eastus"], mem.namespace_for("nicole"): ["Story: the lighthouse keeper"]}
app.memory = SimpleNamespace(namespace=mem.namespace_for(""), recent=lambda n=8: [], search=lambda q: [],
                             save=lambda note, ns: saved.append((ns, note)))
app.memory.recent = lambda n=8: [{"content": x} for x in notes_by_ns.get(app.memory.namespace, [])]
mem.memory_block = lambda notes: " | ".join(n["content"] for n in notes)
mem.write_pending = lambda *a, **k: None
app.stop_watching = lambda: None


def llm_create(**kw):
    local_calls.append(kw)
    if kw.get("stream"):
        return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Here you go.", tool_calls=None))])])
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="a local note"))])


app.llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=llm_create)))
c.local_vision = lambda model: model != "supergemma4-26b-uncensored-v2"

app.transcript = [{"role": "user", "time": "10:00", "text": "how do I lock down stcontoso01"}]
app.set_mode(nicole)
check("into Nicole: Lewis's talk noted by Claude, in his own notes", saved[-1] == (mem.namespace_for(""), "a Claude note"), str(saved))
check("into Nicole: local brain, her model loaded, her voice",
      app.claude is None and loads[-1] == nicole.model and spk.voice_spec == "af_nicole" and shown["brain"] == "local")
check("into Nicole: conversation cleared, her notes only",
      app.history == [] and app.memory.namespace == mem.namespace_for("nicole") and "lighthouse" in app.memory_text and "Contoso" not in app.memory_text)
check("she introduces herself", said[-1].startswith("Hi, it's Nicole, your Creative Studio"), said[-1])

app.set_brain("opus")
check("Claude refused while Nicole's on", app.claude is None and shown["brain"] == "local")

# Her reply: what LM Studio is actually sent
gen = app.generation = 1
list(app._stream_local("write me a short scene", "SCREENSHOT", gen))
kw = local_calls[-1]
system = kw["messages"][0]["content"]
user = kw["messages"][-1]["content"]
check("her reply goes to her model", kw["model"] == nicole.model)
check("her prompt: her instructions and notes, nothing of Lewis or the screen helper",
      "creative writing" in system and "lighthouse" in system and not any(w in system for w in ("Contoso", "Windows 11", "Cloud", "Azure", "Claude Code")), system[:200])
check("text-only model: no screenshot sent", all(p["type"] == "text" for p in user))
check("no Claude Code build tool", all(t["function"]["name"] != "claude_code" for t in kw["tools"]))
check("room for a whole piece", kw["max_tokens"] >= 2000)

app.transcript = [{"role": "user", "time": "10:05", "text": "the keeper finds a body"}]
claude_before = len(claude_notes)
app.set_mode(lewis)
check("out of Nicole: her talk noted by her local model, in her notes, never Claude",
      saved[-1] == (mem.namespace_for("nicole"), "a local note") and len(claude_notes) == claude_before
      and local_calls[-1]["model"] == nicole.model, str(saved[-1]))
check("back to Lewis: Opus again, his voice, his notes only",
      app.claude is app.claude_brain and app.claude.model == "claude-opus-5-5" and spk.voice_spec == "bm_lewis"
      and app.memory.namespace == mem.namespace_for("") and "lighthouse" not in app.memory_text and app.history == [])
check("he introduces himself", said[-1].startswith("Hi, it's Lewis, your Cloud Coach"), said[-1])

# A failed save across the wall is dropped, not merged into the other persona's conversation
app.set_mode(nicole)
app.transcript = [{"role": "user", "time": "10:10", "text": "secret plot twist"}]
app.memory.save = lambda note, ns: (_ for _ in ()).throw(ConnectionError("MemForge down"))
app.save_conversation(background=False, namespace=mem.namespace_for("nicole"))  # pretend it ran late:
app.transcript = [{"role": "user", "time": "10:10", "text": "secret plot twist"}]
app.memory.namespace = mem.namespace_for("")                                     # Lewis is on by now
app.mode = lewis
app.save_conversation(background=False, namespace=mem.namespace_for("nicole"))
check("failed Nicole note isn't merged into Lewis's conversation", not any("plot twist" in t["text"] for t in app.transcript), str(app.transcript))

# 4. The panel / voice name brings the persona
app.mode, app.memory.namespace = lewis, mem.namespace_for("")
app.memory.save = lambda note, ns: saved.append((ns, note))
app.transcript = []
app.pick_voice("af_nicole")
check("picking Nicole's voice brings Nicole", app.mode is nicole and app.claude is None)
app.pick_voice("bf_emma")
check("picking a plain voice leaves her for General, in that voice",
      app.mode is ms["general"] and spk.voice_spec == "bf_emma" and voices.saved() == "bf_emma" and app.claude is app.claude_brain)

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
