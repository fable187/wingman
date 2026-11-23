@echo off
rem Copy this file to local.bat and change what you like. local.bat is ignored by git.
rem Anything set here wins over the defaults in start.bat.

rem --- Wake word and the name it calls itself
rem set WINGMAN_WAKE=buddy
rem set WINGMAN_NAME=Buddy

rem --- Brain: claude (needs ANTHROPIC_API_KEY) or local (LM Studio)
rem set WINGMAN_BRAIN=local
rem set WINGMAN_CLAUDE_EFFORT=medium

rem --- Voice: "uv run python tools\voice_samples.py" writes a sample of each voice to voice-samples\
rem set WINGMAN_VOICE=af_heart
rem set WINGMAN_SPEED=1.0

rem --- Long-term memory in MemForge (optional; see README)
rem set MEMFORGE_TOKEN=your-memforge-token
rem or read the token from MemForge's own .env file:
rem set WINGMAN_MEMFORGE_ENV=C:\path\to\memforge\.env
rem set WINGMAN_MEMFORGE_URL=http://127.0.0.1:3333
rem set WINGMAN_MEMFORGE_NAMESPACE=wingman
