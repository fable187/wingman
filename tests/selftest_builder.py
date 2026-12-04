"""Silent test of Claude Code builds (builder.py) against a fake `claude` command: no subscription use,
no API calls. Checks billing guards, model choice and escalation, progress, follow-ups and stopping."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import json
import os
import tempfile
import time
from pathlib import Path

import builder

HERE = Path(__file__).resolve().parent
failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def wait(b, secs=20):
    t = time.time()
    while time.time() - t < secs and (b.busy() or not b.job or "outcome" not in b.job):
        time.sleep(0.1)


tmp = Path(tempfile.mkdtemp())
log = tmp / "calls.jsonl"
os.environ["FAKE_LOG"] = str(log)
os.environ["ANTHROPIC_API_KEY"] = "sk-test-must-not-reach-claude-code"


def calls():
    return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def new_builder(scenario="ok"):
    os.environ["FAKE_SCENARIO"] = scenario
    events = []
    b = builder.Builder(lambda k, t: events.append((k, t)), claude_cmd=[sys.executable, str(HERE / "fake_claude.py")],
                        build_dir=tmp / "builds")
    return b, events


# 1. Billing guard
b, ev = new_builder()
check("subscription check passes with the key stripped", b.check_subscription() == "")
check("the API key never reaches Claude Code", all(not c["has_api_key"] for c in calls()))
os.environ["FAKE_AUTH"] = "api_key"
check("refuses if not on claude.ai sign-in", "API key" in b.check_subscription())
check("build refused then", b.handle({"action": "build", "project": "x", "brief": "y"}).startswith("Not started"))
del os.environ["FAKE_AUTH"]

# 2. A normal build
log.unlink(missing_ok=True)
b, ev = new_builder()
out = b.handle({"action": "build", "project": "Score Tracker", "brief": "Track darts scores.", "model": "haiku"})
check("build starts", out.startswith("Started") and "haiku" in out, out)
wait(b)
run = [c for c in calls() if "-p" in c["args"]][0]
a = run["args"]
check("runs headless on the chosen model", a[a.index("--model") + 1] == "haiku" and "stream-json" in a)
check("unattended permissions: acceptEdits + allowlist, push refused",
      a[a.index("--permission-mode") + 1] == "acceptEdits" and "Bash(npm:*)" in a and "Bash(git push:*)" in a)
check("never --bare (it ignores the subscription)", "--bare" not in a)
check("works in its own project folder", Path(run["cwd"]).name == "score-tracker" and (Path(run["cwd"]) / "BRIEF.md").exists())
check("no API key in its environment", not run["has_api_key"])
spoken = [t for k, t in ev if k == "say"]
check("says it started", any("starting on Score Tracker, using haiku" in t for t in spoken), str(spoken))
check("milestone spoken from its todo list", any("finished: Set up the project" in t for t in spoken), str(spoken))
check("progress to the panel", any(k == "progress" and "app.py" in t for k, t in ev))
done = [t for k, t in ev if k == "done"]
check("done: summary from Claude Code, model named", done and "score tracker on haiku" in done[0] and "start.bat" in done[0], str(done))
reg = json.loads((tmp / "builds" / ".wingman-builds.json").read_text())
check("project remembered with its session", reg["score-tracker"]["session"] == "sess-1" and reg["score-tracker"]["state"] == "done")

# 3. A change resumes the same session, and can use a different model
log.unlink(missing_ok=True)
out = b.handle({"action": "change", "brief": "Make the buttons blue.", "model": "haiku"})
wait(b)
a = [c for c in calls() if "-p" in c["args"]][0]["args"]
check("change resumes the session", out.startswith("Started") and a[a.index("--resume") + 1] == "sess-1", out)
check("status after", "is done" in b.status(), b.status())
check("list", "Score Tracker" in b.handle({"action": "list"}))
check("a second project with the same name gets its own folder",
      b.handle({"action": "build", "project": "Score Tracker", "brief": "again", "model": "sonnet"}).count("score-tracker-") == 1)
wait(b)

# 4. Escalation: haiku fails, sonnet picks it up in the same session
log.unlink(missing_ok=True)
b, ev = new_builder("error")
b.handle({"action": "build", "project": "Hard App", "brief": "Something tricky.", "model": "haiku"})
wait(b)
time.sleep(0.3)
wait(b)
runs = [c["args"] for c in calls() if "-p" in c["args"]]
check("escalated once, haiku then sonnet", [r[r.index("--model") + 1] for r in runs] == ["haiku", "sonnet"], str(len(runs)))
check("escalation resumes the session", "--resume" in runs[-1] and runs[-1][runs[-1].index("--resume") + 1] == "sess-1")
check("said it handed over", any("handing Hard App to sonnet" in t for k, t in ev if k == "say"))
check("finished on sonnet", any(k == "done" and "on sonnet" in t for k, t in ev), str(ev[-1]))

# 5. Paid extra usage: stopped
b, ev = new_builder("overage")
b.handle({"action": "build", "project": "Big", "brief": "Huge.", "model": "opus"})
wait(b, 15)
check("stopped before paid extra usage", not b.busy() and any(k == "failed" and "extra usage" in t for k, t in ev), str(ev[-1:]))

# 6. Claude Code reporting an API key at start: killed
b, ev = new_builder("apikey")
b.handle({"action": "build", "project": "Keyed", "brief": "x", "model": "haiku"})
wait(b, 15)
check("API key at start: stopped", not b.busy() and any(k == "failed" and "API key" in t for k, t in ev))

# 7. Stop by voice / status while running
b, ev = new_builder("slow")
b.handle({"action": "build", "project": "Slow One", "brief": "x", "model": "sonnet"})
time.sleep(1.5)
st = b.status()
check("status while running", "Slow One" in st and "steps done" in st, st)
check("one build at a time", "still working" in b.handle({"action": "build", "project": "other", "brief": "x"}))
check("stop", "Stopped" in b.stop())
wait(b, 10)
check("stopped for real", not b.busy() and b.job.get("outcome") == "was stopped" and not any(k == "done" for k, _ in ev))

# 8. Wingman's voice shortcuts
os.environ["WINGMAN_SESSION_LOG"] = "off"; os.environ.setdefault("WINGMAN_MEMORY", "off")
import wingman as w
for said in ["how's the build going", "is Claude Code done yet", "status of the build"]:
    check(f"status: {said!r}", bool(w.BUILD_STATUS_RE.search(said)))
for said in ["stop the build", "cancel that build", "kill claude code"]:
    check(f"stop: {said!r}", bool(w.BUILD_STOP_RE.search(said)))
check("'stop the build' doesn't match 'build a stop button'", not w.BUILD_STOP_RE.search("build a stop button"))

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
