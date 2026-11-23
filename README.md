# Wingman

**A hands-free voice assistant that sees your screen and talks you through things on Windows.**

Say "Wingman" and ask out loud: *"Wingman, how do I set up a lifecycle rule on this storage account?"*
It takes a screenshot, works out where you are, and tells you the next step in a natural voice. Then
it **follows along as you work**: when your screen changes it checks your progress and gives the next
step, or steers you back if you went the wrong way. You don't need to type anything or report back.

- **Hands-free.** It's always listening for its name, and follow-ups don't need the name. Talk over it to interrupt, like you would with a person.
- **Sees what you see.** Every question comes with a screenshot of the monitor your mouse is on, with your pointer marked, so "what's this?" works.
- **Follows along.** After a step it watches for your screen to change and settle, then says what's next. It stays quiet when there's nothing new to say.
- **Looks things up.** It searches the web when the answer depends on something that changes, like where a setting lives now or what an error means.
- **Sends text you need exactly.** Commands, code, paths and URLs go to a small chat panel and your clipboard instead of being spelled out.
- **Remembers between sessions** (optional). It writes short notes as you go, so "where did we leave off?" works days later.
- **Your choice of brain.** Claude through Anthropic's API is the smartest. A local vision model in LM Studio keeps everything on your PC.

> Wingman can see and talk, but it can't click or type for you. You stay in control of your PC.

## Requirements

- Windows 10 or 11.
- A microphone. A **headset is strongly recommended**: on open speakers it can hear itself, so interrupting it by talking only works on a headset.
- [uv](https://docs.astral.sh/uv/), which installs the right Python automatically.
- One brain:
  - **Claude (recommended):** an [Anthropic API key](https://console.anthropic.com/). It's paid per use, and each question sends one screenshot.
  - **Local:** [LM Studio](https://lmstudio.ai/) with a vision model such as `qwen/qwen3-vl-30b` (needs about 16 GB of VRAM) or `qwen/qwen3-vl-8b` (smaller and faster, less capable).

Speech recognition ([faster-whisper](https://github.com/SYSTRAN/faster-whisper)) and the voice ([Kokoro](https://github.com/thewh1teagle/kokoro-onnx)) always run locally on your CPU.

## Quick start

```powershell
git clone https://github.com/<you>/wingman.git
cd wingman
powershell -ExecutionPolicy Bypass -File setup.ps1    # Python packages + voice model (~350 MB)
```

To use Claude, set your API key once, then open a new terminal:

```powershell
[Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", "sk-ant-...", "User")
```

Then double-click **`start.bat`**. When it says *"I'm listening"*, say **"Wingman"** and your question.

Without an API key it uses LM Studio instead. Install LM Studio, download a vision model, and
`start.bat` loads it for you.

## Talking to it

| Say | What happens |
|---|---|
| "Wingman, ..." | Starts a conversation. For the next minute, follow-ups don't need the name. |
| *(just keep working)* | After it gives you a step, it watches your screen and gives the next one when you've done it. |
| *(talk while it's speaking)* | Interrupts it (headset only). "Okay" or "mm-hm" while it talks won't stop it. |
| "Stop" / "hold on" / "never mind" | Stops talking. |
| "I've got it" / "stop following" | Stops following along. |
| "That's all" / "goodbye" / "I'm done" | Ends the conversation. Plain "thanks" doesn't. |
| "You still there?" / "Hello?" | Brings it back without its name, within 10 minutes of the last conversation. |
| "Start over" / "new topic" | Clears the conversation so far. |
| "Where did we leave off?" | With memory on, picks up from your last session. |
| "Off the record" / "don't remember this" | Throws away the current conversation, so no note is saved. |

## Settings

Copy `local.example.bat` to `local.bat` and set what you like. `local.bat` isn't committed, and
it overrides the defaults in `start.bat`.

| Variable | Default | What it does |
|---|---|---|
| `WINGMAN_BRAIN` | `claude` if `ANTHROPIC_API_KEY` is set, else `local` | Which brain answers. |
| `WINGMAN_CLAUDE_MODEL` | `claude-opus-5-5` | Claude model. |
| `WINGMAN_CLAUDE_EFFORT` | `low` | How hard Claude thinks: `low` replies fastest, `medium` is more careful but slower. |
| `WINGMAN_MODEL` | `qwen/qwen3-vl-30b` | LM Studio model for the local brain. |
| `WINGMAN_WAKE` | `wingman` | Wake word. Any word works; `off` answers everything it hears. |
| `WINGMAN_NAME` | `Wingman` | What it calls itself. |
| `WINGMAN_VOICE` | `bm_lewis` | Kokoro voice, or a blend like `af_heart+af_bella`. Run `uv run python tools\voice_samples.py` to hear options. |
| `WINGMAN_SPEED` | `1.1` | Talking speed. |
| `WINGMAN_FOLLOWUP` | `60` | Seconds it stays engaged after replying, so follow-ups don't need its name. |
| `WINGMAN_WATCH` | `300` | Stops following along after this many seconds without progress. |
| `WINGMAN_BARGE_IN` | `auto` | Interrupt by talking: `auto` (on for headsets), `on`, `off`. |
| `WINGMAN_SCREEN_WIDTH` | `1440` | Screenshot width sent to the brain. Smaller is faster but blurrier. |
| `WINGMAN_WHISPER` | `small.en` | Speech recognition model. |
| `WINGMAN_MINIMIZE` | `1` | Minimizes its console window, so the console's own scrolling text doesn't count as a screen change. |

## Memory (optional)

Wingman can keep notes in [MemForge](https://github.com/salishforge/memforge), a self-hosted memory
server. When a task finishes, every 20 minutes or 30 exchanges in a long session, when you say goodbye,
and when you quit, it writes a short note: what you were doing, where you got to, and what's next. At
startup it reads its newest notes, and it can search older ones when you mention something from before.

**To switch it on**, install [Git](https://git-scm.com/download/win) and
[Docker Desktop](https://www.docker.com/products/docker-desktop/), start Docker, and run:

```powershell
powershell -ExecutionPolicy Bypass -File memforge\setup-memforge.ps1
```

That sets up a working MemForge in Docker, including fixes for upstream install bugs, and points
Wingman at it. Details are in [memforge/README.md](memforge/README.md).

If you already run MemForge, set `MEMFORGE_TOKEN` instead, or set `WINGMAN_MEMFORGE_ENV` to its
`.env` file. Optional: `WINGMAN_MEMFORGE_URL` (default `http://127.0.0.1:3333`),
`WINGMAN_MEMFORGE_NAMESPACE` (default `wingman`), `WINGMAN_CHECKPOINT` (seconds, default 1200),
`WINGMAN_CHECKPOINT_TURNS` (default 30). Without MemForge, everything else works, and it just forgets
between sessions.

## Privacy

- **Screenshots** are never saved to disk.
  - With the Claude brain, each question and each follow-along check sends one screenshot to Anthropic's API.
  - With the local brain, nothing leaves your PC except web searches. `start.bat` also deletes any LM Studio log that contains screenshots, before and after each session.
- **What you say** is turned into text on your PC. Only that text is sent to the brain.
- **Web searches** go to DuckDuckGo with the local brain, or run through Anthropic with Claude.
- **Memory notes** are short text summaries stored in your own MemForge server. Until a note is written, the conversation's text is kept in `pending_memory.json` so a crash doesn't lose it. Say "off the record" to discard it.
- `session.log` holds the current session's text log for troubleshooting. It's overwritten at every launch.

## Troubleshooting

- **It doesn't respond to its name.** Check `session.log`, which shows everything it heard. If it mishears your wake word, choose a more distinctive one with `WINGMAN_WAKE`.
- **It talks over itself, or answers its own voice.** Use a headset, or set `WINGMAN_BARGE_IN=off`.
- **"Thanks for watching!" shows up in the log.** That's speech recognition inventing words from background noise. Wingman ignores it.
- **The local brain is slow.** Try `qwen/qwen3-vl-8b`, or see `tools\moe_tune.ps1` for splitting a mixture-of-experts model between GPU and RAM.
- **Memory unavailable.** Make sure MemForge is running and the token is right. Wingman keeps working without it.

## Development

The self-tests are plain scripts:

```powershell
uv run python tests\selftest_wake.py      # wake word, speech-recognition noise, re-engaging
uv run python tests\selftest_listen.py    # conversation flow
uv run python tests\selftest_fixes.py     # repetition, interruptions, own-voice filter
uv run python tests\selftest_chat.py      # chat panel: splitting, focus, clipboard
uv run python tests\selftest_watch.py     # screen-change detection (+ a live LM Studio check if loaded)
uv run python tests\selftest_claude.py    # live Claude round trip (makes API calls)
uv run python tests\selftest_memory.py    # live MemForge + Claude, in a throwaway namespace
```

Code map: `wingman.py` (listening, speaking, screen, conversation), `claude_brain.py` (Claude),
`memory.py` (MemForge notes), `chat_panel.py` (the copy panel), `memforge/` (MemForge setup and fixes),
and `tools/` (benchmarks and voice samples).

## License

MIT. See [LICENSE](LICENSE). MemForge is a separate project by SalishForge, also MIT licensed.
`memforge/setup-memforge.ps1` downloads it from its own repository.
