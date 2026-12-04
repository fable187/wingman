"""Wingman's hands: it builds apps by handing them to Claude Code, on your Claude subscription.

You explain an app by voice; Wingman's brain writes a build brief and calls the `claude_code` tool.
That runs Claude Code headless (`claude -p`) in its own folder under D:\\wingman-builds, in the
background, while you keep working. Progress shows in the chat panel, milestones are spoken (taken
from Claude Code's own to-do list), and when it's done Wingman says what was built and how to run it.

Billing: Claude Code bills your API key instead of your subscription whenever ANTHROPIC_API_KEY is in
its environment, and Wingman's environment has one for its own brain. So the key is stripped from
Claude Code's environment, and before every run `claude auth status` must confirm the claude.ai
sign-in with no API key in play; otherwise the build doesn't start. If the subscription runs out and
Claude Code would carry on with paid extra usage, the build is stopped (WINGMAN_BUILD_OVERAGE=allow
lets it continue).

Model: the brain picks haiku, sonnet or opus per job, from how big and how clear it is. Lower models
use less of your plan. If a run on a lower model ends in an error, it's resumed once on the next one up.

What Claude Code may do unattended (nobody is there to approve steps): create and edit files inside
the project folder, and run installs, builds, tests and local git commits. Pushing, deploying, cloud
CLIs and deleting outside the project are refused; it works around anything refused.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

BUILD_DIR = Path(os.environ.get("WINGMAN_BUILD_DIR", r"D:\wingman-builds"))
REGISTRY = BUILD_DIR / ".wingman-builds.json"
ALLOW_OVERAGE = os.environ.get("WINGMAN_BUILD_OVERAGE", "stop").lower() == "allow"
MODELS = ["haiku", "sonnet", "opus"]  # cheapest first; Claude Code's own aliases
DEFAULT_MODEL = os.environ.get("WINGMAN_BUILD_MODEL", "sonnet")
MILESTONE_GAP = 25.0  # seconds between spoken milestones, so they don't pile up

# Unattended permissions: edits inside the project (acceptEdits) plus these. Everything else is refused.
ALLOWED_TOOLS = [
    "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "TodoWrite", "WebSearch", "WebFetch",
    *[f"Bash({c}:*)" for c in (
        "npm", "npx", "node", "pnpm", "yarn", "python", "py", "uv", "pip", "pytest", "dotnet", "go", "cargo",
        "git init", "git add", "git commit", "git status", "git diff", "git log", "git branch", "git checkout",
        "ls", "dir", "mkdir", "cat", "type", "echo", "where", "which", "cd", "pwd", "tree")],
]
DISALLOWED_TOOLS = [f"Bash({c}:*)" for c in (
    "git push", "git remote", "az", "aws", "gcloud", "kubectl", "terraform", "docker push", "npm publish",
    "rm -rf /", "del /s", "rmdir /s", "format", "shutdown", "reg", "curl", "wget", "ssh", "scp")]

BUILD_PROMPT = """You're building software that the user described by voice to their assistant, Wingman, who wrote the brief below for you.

How to work:
- Work only in the current folder. It's a fresh project folder (a git repo) unless files are already there from an earlier run.
- Nobody can answer questions while you work, so make sensible choices yourself and write your assumptions in README.md.
- Keep it simple and easy to run on Windows. Prefer few dependencies.
- Use your todo list for the main steps, with short plain names like "Set up the project" or "Add the scores screen"; the user hears them as progress.
- Check that it runs (start it, or run its tests) before you finish. Make a local git commit of the working version (git add, then git commit -m; the git identity is already set, so don't change any git config). If the commit fails, skip it and say so in the summary rather than trying workarounds. Never push, publish or deploy.
- End your final message with a line starting "SUMMARY:" then two or three plain spoken sentences for the user: what you built, how to start it, and anything they need to do. No markdown, no long paths or commands in the summary (they're in the README).
"""

TOOL = {
    "name": "claude_code",
    "description": (
        "Have Claude Code build or change software for the user, in the background, on their Claude subscription "
        "(not the API). Actions: 'build' proposes a new project from a complete brief; 'change' proposes new "
        "instructions for an existing project; 'status' says how the current build is going; 'stop' stops it; 'list' "
        "names past projects. 'build' and 'change' never start anything themselves: the user's own go-ahead, in their "
        "next message, starts it. "
        "Choose the model by the job: 'haiku' for small, clear work (a single script, a simple page, a small tweak or "
        "fix); 'sonnet' for a typical app (a few screens or commands, a small API, a modest game); 'opus' for complex "
        "or ambiguous work (several parts working together, tricky logic, security, cloud setup), or when a lower "
        "model already struggled. Lower models use less of the user's plan."),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["build", "change", "status", "stop", "list"]},
            "project": {"type": "string", "description": "Short project name, e.g. 'storm dashboard'. For change: which project (default: the latest)."},
            "brief": {"type": "string", "description": "For build: the complete brief for an engineer: purpose, who uses it, features, screens or commands, data, any tech they named, what done looks like. For change: what to change."},
            "model": {"type": "string", "enum": MODELS},
        },
        "required": ["action"],
    },
}

PROMPT = """

You can have Claude Code build software for them with the claude_code tool. It runs in the background on their Claude subscription, in its own folder under {dir}, and can't ask questions while it works. When they describe an app: ask two or three short questions at most, only about essentials that are unclear (what it's for, how they'll use it, must-have features, any tech they want). Then call claude_code with action build and the full brief: that only proposes it, nothing starts yet. In the same reply, put the full brief in a show block, read them a one-sentence summary, say which model you'd use and why in a few words, and ask them to say go ahead. Their go-ahead starts it directly, without you, so never say it has started. If they want something different, propose again with the new brief. Pick the cheapest model that can do the job well. For changes to something already built, use action change, which is proposed and confirmed the same way. You'll be told about progress and when it's done."""


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:40] or "app"


def _git_identity() -> tuple[str, str]:
    """Who the project commits are by: git's own setting if there is one, else the identity in Wingman's
    own repo, else plain "Wingman". Passed as environment variables, so no git config is changed."""
    def get(key: str) -> str:
        try:
            return subprocess.run(["git", "config", key], cwd=Path(__file__).parent, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=10).stdout.strip()
        except Exception:
            return ""
    return get("user.name") or "Wingman", get("user.email") or "wingman@localhost"


_IDENTITY: tuple[str, str] | None = None


def subscription_env() -> dict:
    """Wingman's environment minus anything that would make Claude Code bill the API, plus a git
    identity so the project's commits work on a PC with no global git name and email."""
    global _IDENTITY
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
              "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "VIRTUAL_ENV"):
        env.pop(k, None)
    if _IDENTITY is None:
        _IDENTITY = _git_identity()
    for role in ("AUTHOR", "COMMITTER"):
        env.setdefault(f"GIT_{role}_NAME", _IDENTITY[0])
        env.setdefault(f"GIT_{role}_EMAIL", _IDENTITY[1])
    return env


def short_model(name: str) -> str:
    return next((m for m in MODELS if m in (name or "")), name or "?")


class Builder:
    def __init__(self, on_event, claude_cmd: list[str] | None = None, build_dir: Path = BUILD_DIR) -> None:
        """on_event(kind, text): kind is 'progress' (chat panel only), 'say' (speak it), or 'done' /
        'failed' (speak it and remember it). Called from the builder's own thread."""
        self.on_event = on_event
        exe = shutil.which("claude")
        self.cmd = claude_cmd or ([exe] if exe else None)
        self.dir = build_dir
        self.registry = build_dir / REGISTRY.name
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.job: dict | None = None  # the build running now
        self.stopping = False

    # --- the tool the brain calls
    def handle(self, inp: dict) -> str:
        action = inp.get("action", "")
        if action == "build":
            return self.start(inp.get("project") or "app", inp.get("brief") or "", inp.get("model") or DEFAULT_MODEL)
        if action == "change":
            return self.change(inp.get("brief") or "", inp.get("project") or "", inp.get("model") or DEFAULT_MODEL)
        if action == "status":
            return self.status()
        if action == "stop":
            return self.stop()
        if action == "list":
            projects = self._load()
            if not projects:
                return "No projects yet."
            return "Projects: " + "; ".join(f"{p['name']} ({p.get('state', '?')}, {p.get('updated', '')[:16]})"
                                             for p in sorted(projects.values(), key=lambda p: p.get("updated", ""), reverse=True))
        return f"Unknown action {action!r}."

    # --- billing guard
    def check_subscription(self) -> str:
        """'' if Claude Code would run on the claude.ai subscription, else why not."""
        if not self.cmd:
            return "Claude Code isn't installed (no 'claude' command found)."
        try:
            out = subprocess.run([*self.cmd, "auth", "status"], env=subscription_env(), capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=30)
            info = json.loads(out.stdout[out.stdout.find("{"):])
        except Exception as e:
            return f"couldn't check Claude Code's sign-in ({e})."
        if not info.get("loggedIn"):
            return "Claude Code isn't signed in. Run claude and sign in with your Claude account."
        if info.get("authMethod") != "claude.ai" or info.get("apiKeySource") not in (None, "none"):
            return "Claude Code would bill an API key rather than your subscription, so I didn't start it."
        return ""

    # --- starting and continuing
    def start(self, name: str, brief: str, model: str) -> str:
        if not brief.strip():
            return "No brief given: write the full brief first."
        if self.busy():
            return f"Claude Code is still working on {self.job['name']}. Say stop the build first, or wait."
        why = self.check_subscription()
        if why:
            return "Not started: " + why
        projects = self._load()
        key = slug(name)
        while key in projects:  # never overwrite an earlier project
            key = f"{slug(name)}-{dt.datetime.now():%m%d-%H%M}"
            if key in projects:
                key += "-2"
        folder = self.dir / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "BRIEF.md").write_text(f"# {name}\n\n{brief.strip()}\n", encoding="utf-8")
        if not (folder / ".git").exists() and shutil.which("git"):
            subprocess.run(["git", "init", "-q"], cwd=folder, capture_output=True)
        projects[key] = {"name": name, "folder": str(folder), "session": "", "model": model,
                         "created": dt.datetime.now().isoformat(timespec="seconds"), "state": "starting"}
        self._save(projects)
        self._launch(key, name, folder, BUILD_PROMPT + "\n# Brief\n\n" + brief.strip(), model, session="")
        return (f"Started. Claude Code is building {name} on {model}, in {folder}. "
                "Tell them briefly; progress will come in on its own.")

    def change(self, instructions: str, name: str, model: str) -> str:
        if not instructions.strip():
            return "No instructions given."
        if self.busy():
            return f"Claude Code is still working on {self.job['name']}. Say stop the build first, or wait."
        projects = self._load()
        key = self._find(projects, name)
        if not key:
            return "No such project. Projects: " + ", ".join(p["name"] for p in projects.values()) if projects else "No projects yet."
        why = self.check_subscription()
        if why:
            return "Not started: " + why
        p = projects[key]
        prompt = ("The user asked for a change (via Wingman):\n\n" + instructions.strip() +
                  "\n\nSame rules as before: check it still runs, commit locally, end with a SUMMARY: line.")
        self._launch(key, p["name"], Path(p["folder"]), prompt, model, session=p.get("session", ""))
        return f"Started. Claude Code is changing {p['name']} on {model}."

    # --- status and stopping
    def busy(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def status(self) -> str:
        j = self.job
        if not j:
            return "Nothing has been built this session."
        if not self.busy():
            return f"The last build, {j['name']}, {j.get('outcome', 'has finished')}."
        mins = (time.time() - j["started"]) / 60
        done = [t for t in j["todos"] if t["status"] == "completed"]
        doing = next((t["content"] for t in j["todos"] if t["status"] == "in_progress"), "")
        parts = [f"Claude Code has been on {j['name']} for {mins:.0f} minutes, on {j['model']}."]
        if j["todos"]:
            parts.append(f"{len(done)} of {len(j['todos'])} steps done.")
        if doing:
            parts.append(f"Now: {doing}.")
        elif j["last"]:
            parts.append(f"Last thing it did: {j['last']}.")
        return " ".join(parts)

    def stop(self) -> str:
        if not self.busy():
            return "No build is running."
        self.stopping = True
        self._kill()
        return f"Stopped the build of {self.job['name']}. What it made so far is still in its folder."

    # --- running Claude Code
    def _launch(self, key: str, name: str, folder: Path, prompt: str, model: str, session: str,
                escalated: bool = False) -> None:
        self.stopping = False
        started = self.job["started"] if escalated and self.job else time.time()
        self.job = {"key": key, "name": name, "folder": str(folder), "model": model, "started": started,
                    "todos": [], "last": "", "spoken_at": 0.0, "escalated": escalated, "prompt": prompt}
        threading.Thread(target=self._run, args=(prompt, model, session), daemon=True, name="claude-code").start()

    def _args(self, model: str, session: str) -> list[str]:
        args = [*self.cmd, "-p", "--output-format", "stream-json", "--verbose", "--model", model,
                "--permission-mode", "acceptEdits",
                "--allowedTools", *ALLOWED_TOOLS, "--disallowedTools", *DISALLOWED_TOOLS]
        if session:
            args += ["--resume", session]
        return args

    def _run(self, prompt: str, model: str, session: str) -> None:
        j = self.job
        if not j["escalated"]:
            self.on_event("say", f"Claude Code is starting on {j['name']}, using {model}.")
        self.on_event("progress", f"{j['name']}: starting on {model}")
        result: dict = {}
        try:
            self.proc = subprocess.Popen(
                self._args(model, session), cwd=j["folder"], env=subscription_env(),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.proc.stdin.write(prompt)  # via stdin: no command-line length or quoting limits
            self.proc.stdin.close()
            for line in self.proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if self._event(event, result):
                    break
            self.proc.wait()
        except Exception as e:
            result = {"is_error": True, "result": f"couldn't run Claude Code: {e}"}
        self._finish(result, model)

    def _event(self, e: dict, result: dict) -> bool:
        """Handle one stream-json event. True means stop reading (the build was stopped)."""
        j = self.job
        kind = e.get("type")
        if kind == "system" and e.get("subtype") == "init":
            if e.get("apiKeySource") not in (None, "none"):  # belt and braces: never bill the API
                self.on_event("failed", "Claude Code tried to use an API key instead of your subscription, so I stopped it.")
                self.stopping = True
                self._kill()
                return True
            self._remember(session=e.get("session_id", ""), state="building")
        elif kind == "assistant":
            for b in e.get("message", {}).get("content", []):
                if b.get("type") == "tool_use":
                    self._tool_used(b.get("name", ""), b.get("input") or {})
        elif kind == "rate_limit_event":
            info = e.get("rate_limit_info") or {}
            if info.get("isUsingOverage") and not ALLOW_OVERAGE:
                when = info.get("resetsAt")
                at = dt.datetime.fromtimestamp(when).strftime("%I:%M %p").lstrip("0") if when else "later"
                self.on_event("failed", f"Claude Code hit your plan's limit and was about to use paid extra usage, "
                                        f"so I stopped {j['name']}. Your limit resets at {at}; say continue the build then.")
                self.stopping = True
                self._kill()
                return True
            if info.get("status") not in (None, "allowed", "allowed_warning"):
                when = info.get("resetsAt")
                at = dt.datetime.fromtimestamp(when).strftime("%I:%M %p").lstrip("0") if when else "later"
                self.on_event("say", f"Heads up: Claude Code is hitting your plan's limit. It resets at {at}.")
        elif kind == "result":
            result.update(e)
            self._remember(session=e.get("session_id", ""))
        return False

    def _tool_used(self, name: str, inp: dict) -> None:
        j = self.job
        if name == "TodoWrite":
            todos = [{"content": str(t.get("content", "")), "status": t.get("status", "")} for t in inp.get("todos", [])]
            before = {t["content"] for t in j["todos"] if t["status"] == "completed"}
            j["todos"] = todos
            newly = [t["content"] for t in todos if t["status"] == "completed" and t["content"] not in before]
            if newly:
                done = sum(t["status"] == "completed" for t in todos)
                self.on_event("progress", f"{j['name']}: done {', '.join(newly)} ({done}/{len(todos)})")
                if time.time() - j["spoken_at"] > MILESTONE_GAP and done < len(todos):
                    j["spoken_at"] = time.time()
                    self.on_event("say", f"Claude Code finished: {newly[-1]}.")
            return
        path = inp.get("file_path") or inp.get("path") or ""
        if name in ("Write", "Edit", "MultiEdit") and path:
            j["last"] = f"{'writing' if name == 'Write' else 'editing'} {Path(path).name}"
        elif name == "Bash":
            j["last"] = "running " + str(inp.get("description") or inp.get("command", ""))[:60]
        elif name in ("WebSearch", "WebFetch"):
            j["last"] = "looking something up"
        else:
            return
        self.on_event("progress", f"{j['name']}: {j['last']}")

    def _finish(self, result: dict, model: str) -> None:
        j = self.job
        text = str(result.get("result") or "")
        m = re.search(r"SUMMARY:\s*(.+)", text, re.S)
        summary = (m.group(1) if m else text).strip()
        summary = re.sub(r"\s+", " ", summary)[:600]
        if self.stopping:
            j["outcome"] = "was stopped"
            self._remember(state="stopped")
            return
        failed = result.get("is_error") or result.get("subtype", "success") != "success" or not result
        if failed and not j["escalated"] and model in MODELS[:-1] and result.get("session_id"):
            # A cheaper model got stuck: carry on in the same session on the next one up, once.
            nxt = MODELS[MODELS.index(model) + 1]
            j["escalated"] = True
            self.on_event("say", f"Claude Code got stuck on {model}, so I'm handing {j['name']} to {nxt} to finish it.")
            self._remember(model=nxt)
            self._launch(j["key"], j["name"], Path(j["folder"]),
                         "The previous attempt ran into problems. Pick up from where it left off and finish the job, "
                         "following the original brief in BRIEF.md. End with a SUMMARY: line.",
                         nxt, session=result.get("session_id", ""), escalated=True)
            return
        if failed:
            j["outcome"] = "ran into a problem"
            self._remember(state="failed")
            self.on_event("failed", f"Claude Code ran into a problem with {j['name']}: {summary[:300] or 'no details'}. "
                                    "The work so far is in its folder.")
            return
        mins = (time.time() - j["started"]) / 60
        j["outcome"] = "is done"
        self._remember(state="done")
        self.on_event("done", f"{j['name']} is ready, after {mins:.0f} minutes on {short_model(model)}. {summary}")

    def _kill(self) -> None:
        p = self.proc
        if p and p.poll() is None:
            # The whole tree: Claude Code may have started npm, a dev server, tests...
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)

    # --- remembering projects across sessions
    def _load(self) -> dict:
        try:
            return json.loads(self.registry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, projects: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.registry.write_text(json.dumps(projects, indent=1), encoding="utf-8")

    def _remember(self, **fields) -> None:
        with self.lock:
            projects = self._load()
            p = projects.get(self.job["key"])
            if p is None:
                return
            p.update({k: v for k, v in fields.items() if v})
            p["updated"] = dt.datetime.now().isoformat(timespec="seconds")
            self._save(projects)

    @staticmethod
    def _find(projects: dict, name: str) -> str:
        if not projects:
            return ""
        if name:
            s = slug(name)
            for key, p in projects.items():
                if key == s or slug(p["name"]) == s or s in key:
                    return key
            return ""
        return max(projects, key=lambda k: projects[k].get("updated", projects[k].get("created", "")))
