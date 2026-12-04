@echo off
title Wingman
cd /d "%~dp0"
rem Your own settings go in local.bat (copy local.example.bat). It isn't committed, and its values
rem win over the defaults below.
rem (Full path: with NoDefaultCurrentDirectoryInExePath set, cmd won't run a bare "local.bat".)
if exist "%~dp0local.bat" call "%~dp0local.bat"
rem Brain: "claude" uses Claude through Anthropic's API (needs ANTHROPIC_API_KEY; screenshots and
rem what you say are sent to Anthropic). "local" keeps everything on this PC using LM Studio.
if not defined WINGMAN_BRAIN set WINGMAN_BRAIN=claude
rem Claude model and thinking depth (low = quickest replies; medium = more careful, slower).
if not defined WINGMAN_CLAUDE_MODEL set WINGMAN_CLAUDE_MODEL=claude-opus-5-5
if not defined WINGMAN_CLAUDE_EFFORT set WINGMAN_CLAUDE_EFFORT=low
rem Local vision model, used when WINGMAN_BRAIN=local or when Claude isn't available.
if not defined WINGMAN_MODEL set WINGMAN_MODEL=qwen/qwen3-vl-30b
rem Voice: one name (am_michael) or a blend (af_heart+af_bella). To hear them all, run
rem "uv run python tools\voice_samples.py" and listen to the files in voice-samples\.
if not defined WINGMAN_VOICE set WINGMAN_VOICE=bm_lewis
rem Talking speed: 1.0 is natural, 1.1 a bit brisk.
if not defined WINGMAN_SPEED set WINGMAN_SPEED=1.1

if /i "%WINGMAN_BRAIN%"=="claude" if not defined ANTHROPIC_API_KEY (
  echo No ANTHROPIC_API_KEY found, so using the local model instead.
  set WINGMAN_BRAIN=local
)
if /i "%WINGMAN_BRAIN%"=="local" (
  rem Make sure LM Studio's server is up. Wingman loads the model itself: the one picked under Local in
  rem the chat panel last time, else WINGMAN_MODEL.
  where lms >nul 2>&1 || echo LM Studio's "lms" command wasn't found. Install LM Studio and run it once.
  call lms server start >nul 2>&1
)
rem LM Studio logs every request, screenshots included; wipe those logs before and after each session.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0purge_logs.ps1"
uv run python wingman.py
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0purge_logs.ps1"
pause
