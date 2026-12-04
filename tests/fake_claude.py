"""A stand-in for the `claude` command, for tests/selftest_builder.py. Speaks just enough of Claude Code's
stream-json to drive builder.py. FAKE_SCENARIO picks what happens; every call is logged to FAKE_LOG."""
import json
import os
import sys
import time

args = sys.argv[1:]
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "cwd": os.getcwd(), "has_api_key": "ANTHROPIC_API_KEY" in os.environ}) + "\n")

if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": os.environ.get("FAKE_AUTH", "claude.ai"),
                      "subscriptionType": "pro", **({"apiKeySource": "ANTHROPIC_API_KEY"} if "ANTHROPIC_API_KEY" in os.environ else {})}))
    sys.exit(0)

prompt = sys.stdin.read()
model = args[args.index("--model") + 1]
resumed = "--resume" in args
scenario = os.environ.get("FAKE_SCENARIO", "ok")
session = "sess-1"


def emit(**e):
    print(json.dumps(e), flush=True)


emit(type="system", subtype="init", session_id=session, model=model,
     apiKeySource="ANTHROPIC_API_KEY" if scenario == "apikey" else "none")
todos = [{"content": "Set up the project", "status": "in_progress"}, {"content": "Add the scores screen", "status": "pending"}]
emit(type="assistant", message={"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": todos}}]})
emit(type="assistant", message={"content": [{"type": "tool_use", "name": "Write", "input": {"file_path": os.path.join(os.getcwd(), "app.py")}}]})
if scenario == "overage":
    emit(type="rate_limit_event", rate_limit_info={"status": "allowed", "isUsingOverage": True, "resetsAt": int(time.time()) + 3600})
    time.sleep(30)  # it would carry on; the builder must kill it
if scenario == "slow":
    time.sleep(30)
todos[0]["status"] = "completed"
todos[1]["status"] = "in_progress"
emit(type="assistant", message={"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": todos}}]})
if scenario == "error" and model == "haiku":
    emit(type="result", subtype="error_during_execution", is_error=True, result="Tests kept failing.", session_id=session)
    sys.exit(1)
todos[1]["status"] = "completed"
emit(type="assistant", message={"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": todos}}]})
emit(type="result", subtype="success", is_error=False, session_id=session,
     result=f"All done.\n\nSUMMARY: I built a score tracker on {model}. Run start.bat to open it. Nothing else needed.")
