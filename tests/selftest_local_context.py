"""Silent test of the local model's context check: LM Studio and its lms tool are faked.
Pass --live to also run it against the real LM Studio (may reload the model, about 10 seconds)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import subprocess
from types import SimpleNamespace

import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


if "--live" in sys.argv:
    print("live:", c.ensure_local_context(lambda: print("  (reloading...)")) or "fine")
    m = next(m for m in c.httpx.get(c.LMSTUDIO_URL.rsplit("/v1", 1)[0] + "/api/v0/models").json()["data"] if m["id"] == c.MODEL)
    check("live: model has room", m["state"] == "loaded" and m["loaded_context_length"] >= c.LOCAL_CONTEXT, str(m))
    sys.exit(1 if failures else 0)

real_get, real_run, real_lms = c.httpx.get, subprocess.run, c._lms


def scenario(state, ctx, lms="lms", rc=0):
    calls, loading = [], []
    c.httpx.get = lambda *a, **k: SimpleNamespace(json=lambda: {"data": [
        {"id": "other/model", "state": "loaded", "loaded_context_length": 2048, "max_context_length": 8192},
        {"id": c.MODEL, "state": state, "loaded_context_length": ctx, "max_context_length": 262144}]})
    subprocess.run = lambda args, **k: (calls.append(args[1:]), SimpleNamespace(returncode=rc, stdout="", stderr="out of memory"))[1]
    c._lms = lambda: lms
    problem = c.ensure_local_context(lambda: loading.append(1))
    return problem, calls, loading


p, calls, loading = scenario("loaded", 16384)
check("big enough: left alone", p is None and calls == [] and loading == [])
p, calls, loading = scenario("loaded", 4096)
check("too small: unload then reload with 16k", p is None and calls == [
    ["unload", c.MODEL], ["load", c.MODEL, "--context-length", "16384", "--identifier", c.MODEL, "-y"]] and loading == [1], str(calls))
p, calls, _ = scenario("not-loaded", None)
check("not loaded: loaded with 16k up front, no unload", calls == [["load", c.MODEL, "--context-length", "16384", "--identifier", c.MODEL, "-y"]], str(calls))
p, calls, _ = scenario("loaded", 4096, lms=None)
check("no lms tool: explains what to change", calls == [] and "Context Length" in (p or ""), str(p))
p, calls, _ = scenario("loaded", 4096, rc=1)
check("load fails: reports why", "out of memory" in (p or ""), str(p))
c.httpx.get = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
check("LM Studio down: no complaint here", c.ensure_local_context() is None)
check("the error from the log gets a useful hint",
      "reloading" in c.Wingman._hint(Exception("request (4681 tokens) exceeds the available context size (4096 tokens), try increasing it")))
c.httpx.get, subprocess.run, c._lms = real_get, real_run, real_lms

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
