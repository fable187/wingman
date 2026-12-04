@echo off
rem Copy this file to local.bat and change what you like. local.bat is ignored by git.
rem Anything set here wins over the defaults in start.bat.

rem --- Wake word and the name it calls itself
rem set WINGMAN_WAKE=buddy
rem set WINGMAN_NAME=Buddy

rem --- Mode to start in (general, azure, jobs, linkedin, or any file in modes\). Switch by voice:
rem     "Wingman, switch to job mode". Tell it about yourself in me.md (copy me.example.md).
rem set WINGMAN_MODE=azure

rem --- Brain: claude (needs ANTHROPIC_API_KEY) or local (LM Studio)
rem set WINGMAN_BRAIN=local
rem Context the local model is (re)loaded with; LM Studio's own default of 4096 is too small:
rem set WINGMAN_LOCAL_CONTEXT=16384
rem set WINGMAN_CLAUDE_EFFORT=medium
rem Cheaper models for follow-along checks and memory notes (see "Costs" in README.md):
rem set WINGMAN_WATCH_MODEL=claude-haiku-5-5
rem set WINGMAN_NOTE_MODEL=claude-haiku-5-5
rem Haiku first decides whether a follow-along check needs a reply (default); off sends all to the watch model:
rem set WINGMAN_WATCH_GATE=off
rem Save follow-along screenshots to bench\ for tools\watch_bench.py (turn off when you have enough):
rem set WINGMAN_CAPTURE=on

rem --- Building apps with Claude Code, on your Claude subscription (see README)
rem set WINGMAN_BUILD=off
rem set WINGMAN_BUILD_DIR=D:\wingman-builds
rem set WINGMAN_BUILD_MODEL=sonnet
rem set WINGMAN_BUILD_OVERAGE=allow

rem --- Privacy and pacing. Mic and Screen buttons and the Follow pace are also in the chat panel.
rem How often it checks your screen while following along: live, 30, 45s, 2m, or off
rem set WINGMAN_FOLLOW=30
rem Start with screen sharing off (turning it off is also remembered between launches):
rem set WINGMAN_SCREEN=off
rem Hotkeys for mute and screen sharing (pynput format), or off. Keep the quotes: < and > mean something to cmd.
rem set "WINGMAN_MUTE_KEY=<ctrl>+<shift>+m"
rem set "WINGMAN_SCREEN_KEY=<ctrl>+<shift>+s"

rem --- Chat panel: shown at launch (show), or only when there's something to copy (hide)
rem set WINGMAN_PANEL=hide

rem --- Pointer ring around things it wants you to find (on by default)
rem set WINGMAN_POINT=off
rem A sharp close-up before ringing something: auto (Haiku and local), on (every model), off
rem set WINGMAN_POINT_REFINE=on

rem --- Voice: "uv run python tools\voice_samples.py" writes a sample of each voice to voice-samples\
rem set WINGMAN_VOICE=af_heart
rem set WINGMAN_SPEED=1.0

rem --- Notes you ask it to write down (see "Notes" in README). Default: OneDrive\Wingman Notes
rem set WINGMAN_NOTES_PATH=%OneDrive%\Wingman Notes
rem set WINGMAN_NOTES=off

rem --- Chat with it on Discord (optional; see "Chat on Discord" in README). Only DMs from this
rem     user ID are answered. Keep the token secret: local.bat isn't committed.
rem set WINGMAN_DISCORD_TOKEN=your-bot-token
rem set WINGMAN_DISCORD_OWNER=123456789012345678
rem Builds from Discord (off by default; still need your go-ahead):
rem set WINGMAN_DISCORD_BUILD=on

rem --- Long-term memory in MemForge (optional; see README)
rem set MEMFORGE_TOKEN=your-memforge-token
rem or read the token from MemForge's own .env file:
rem set WINGMAN_MEMFORGE_ENV=C:\path\to\memforge\.env
rem set WINGMAN_MEMFORGE_URL=http://127.0.0.1:3333
rem set WINGMAN_MEMFORGE_NAMESPACE=wingman
