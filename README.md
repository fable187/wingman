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
- **Points things out.** When you need to find something ("where's the lifecycle setting?"), a glowing ring appears around it on your screen for a few seconds, with a short label. Clicks go straight through it.
- **Sends text you need exactly.** Commands, code, paths and URLs go to a small chat panel and your clipboard instead of being spelled out.
- **Talks in shorthand.** Long IDs, serial and account numbers, keys and deep paths are referred to the way a person would: "the serial ending in 4F2A", "helpers dot py in the utils folder".
- **Chat from your phone** (optional). DM it on Discord and carry on the same conversation by text. See [Chat on Discord](#chat-on-discord-optional).
- **Remembers between sessions** (optional). It writes short notes as you go, so "where did we leave off?" works days later.
- **Your choice of brain.** Claude through Anthropic's API is the smartest. A local vision model in LM Studio keeps everything on your PC.

> Wingman can see, talk and point, but it can't click or type for you. You stay in control of your PC.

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
| "Mute" / "I'm jumping on a call" | Mutes it: the mic's audio is thrown away before anything listens to it, so nothing is heard, transcribed or sent. It also stops talking and following along, and holds build news until you're back. It can't hear you ask to unmute, so press **Ctrl+Alt+M** or click **Mic** in the chat panel (or say "unmute" in Discord). |
| "Stop looking at my screen" / "screen sharing off" | Turns screen sharing off: no screenshots at all, for questions or follow-along, until you turn it back on. It knows, and says so rather than guessing what's on screen. "Share my screen" / "you can look at my screen again", **Ctrl+Alt+S**, or **Screen** in the chat panel turns it back on. Kept for next launch. |
| "Check my screen every 30 seconds" / "follow along every two minutes" / "follow along live" / "turn off follow along" | How often it checks your screen on its own while following along: live (whenever the screen changes and settles), at most every N seconds, or never (it then asks you to tell it when you've done a step). Same as **Follow** in the chat panel. Fewer checks means fewer API calls. Kept for next launch. |
| "That's all" / "goodbye" / "I'm done" | Ends the conversation. Plain "thanks" doesn't. |
| "You still there?" / "Hello?" | Brings it back without its name, within 10 minutes of the last conversation. |
| "Start over" / "new topic" | Clears the conversation so far. |
| "Where did we leave off?" | With memory on, picks up from your last session. |
| "Off the record" / "don't remember this" | Throws away the current conversation, so no note is saved. |
| "Switch to job mode" / "LinkedIn mode" | Changes what it's set up to help with. See [Modes](#modes). |
| "Switch to Haiku" / "use Sonnet" / "go back to Opus" / "use the local model" | Changes the model on the fly. The conversation carries on. Same as the Model buttons in the chat panel. |
| "Switch to Qwen 3.6" / "use the 8B model" / "load VL thirty B" | Picks which local model to use and switches to it, loading it in LM Studio. Name it by version or size; if two models fit, it asks you to be more specific. Same as clicking **Local ▾** in the chat panel and choosing from the list. Kept for next launch. |
| "What model are you using?" | Says which model is answering. |
| "Change your voice to Emma" / "use the Lewis voice" | Swaps voice on the spot and introduces itself in it. Same as **Voice** in the chat panel. Kept for next launch. |
| "What voice is this?" | Says which voice it's using. |
| "I want an app that..." | Describe it; it asks a question or two, shows the brief, and on your "yes" has Claude Code build it. See [Building apps](#building-apps-with-claude-code). |
| "Tell Claude Code to add dark mode" | Changes an app it built, carrying on from where it left off. |
| "How's the build going?" / "Stop the build" | Progress, or stops it (keeps what's been made). |
| "Show the panel" | Opens the chat panel: model buttons, this session's cost, and everything it's put there to copy. |
| "What mode are you in?" | Says the current mode and the others it can switch to. |

## Modes

Wingman helps with anything on screen, but a mode tunes it for one kind of work: extra know-how,
what to watch out for, and its own memory notes. It comes with:

| Mode | Say | Good for |
|---|---|---|
| General | "general mode" | Anything. No extra instructions. |
| Cloud: **Lewis**, Cloud Coach | "Azure mode", "AWS mode", "switch to Lewis" | Azure and AWS: portals, CLIs, Bicep and CloudFormation, certification learning. Flags cost and security gotchas, keeps up with portal changes, and maps one cloud to the other. |
| Creative Studio: **Nicole** | "switch to Nicole", "studio mode" | Private, local-only content writing with no filters. See [Personas](#personas). |
| Job applications | "job mode" | Reads the posting on screen, says how well it fits you, drafts cover letters and application answers into the chat panel, and checks the form before you submit. |
| LinkedIn | "LinkedIn mode" | Headline, About and experience rewrites sized to LinkedIn's limits, and outreach messages. |

Job applications and LinkedIn share one set of notes ("career"), separate from your Azure notes, so
"where did we leave off?" answers about the right thing. Switching mode saves the conversation so far
under the old mode first.

**Tell it about yourself** for the career modes: copy `me.example.md` to `me.md` and fill it in
(roles you want, experience, skills, how you like to come across). It's used in every mode and never
committed. Wingman sticks to the facts in it and asks when something's missing, so it won't invent
experience on your applications.

**Add your own mode** by dropping a Markdown file in `modes/`, e.g. `modes/budget.md`:

```markdown
---
name: Budgeting
say: budget, money, spreadsheet
memory: money
notes: Name the spreadsheet, the month, and which categories changed.
---
In this mode you're helping them keep their household budget in Excel. ...
```

`say` lists other words that select it, `memory` gives it its own notes (leave it out to share the
main notes), and `notes` says what its memory notes should capture. Everything under the header is
added to the brain's instructions. Start in a mode with `WINGMAN_MODE`.

### Personas

A mode with a `voice:` is a persona: that voice belongs to it. Picking the voice under **Voice** in the
chat panel, or saying "switch to Lewis" / "let me talk to Nicole", switches to the mode. The persona
introduces itself in its voice ("Hi, it's Lewis, your Cloud Coach"). Picking any other voice goes back to
General mode in that voice. Optional header lines:

| Line | Does |
|---|---|
| `voice: bm_lewis` | The persona's voice; its name ("Lewis") is what you call it. |
| `title: Cloud Coach` | Its role, said when it introduces itself and shown in the panel ("Lewis Cloud"). |
| `brain: local` | Always the local model in this mode; the Claude buttons are refused until you leave it. |
| `model: some-model` | Its own LM Studio model. Wingman loads it (and unloads its other models to free the GPU). |
| `private: yes` | Sealed off. See below. |

**Private personas** (Nicole) are kept completely apart from everything else:

- **Own notes.** A separate MemForge namespace (`<namespace>-nicole`), so she can't recall what Lewis
  or any other mode knows, and they can't recall hers.
- **Never Claude.** Replies *and* memory notes are written by her local model, so her conversations never
  leave your PC (web searches she chooses to run aside).
- **Fresh conversation.** Switching in or out clears the conversation, as with any mode change. If a note
  fails to save after you've switched, it's dropped rather than carried across.
- **Nothing shared in the prompt.** Her own instructions only: no `me.md`, no screen-helper rules, no
  Claude Code builds, and no mention of the other modes (they aren't told about her either).
- **Writes into the chat panel.** Stories, posts and scripts go to the panel and clipboard; she says a
  line or two about them rather than reading them out. A text-only model gets no screenshots and doesn't
  follow along.

## Settings

Copy `local.example.bat` to `local.bat` and set what you like. `local.bat` isn't committed, and
it overrides the defaults in `start.bat`.

| Variable | Default | What it does |
|---|---|---|
| `WINGMAN_BRAIN` | `claude` if `ANTHROPIC_API_KEY` is set, else `local` | Which brain answers. |
| `WINGMAN_CLAUDE_MODEL` | `claude-opus-5-5` | Claude model. |
| `WINGMAN_CLAUDE_EFFORT` | `low` | How hard Claude thinks: `low` replies fastest, `medium` is more careful but slower. |
| `WINGMAN_MODEL` | `qwen/qwen3-vl-30b` | LM Studio model for the local brain. It needs vision. A model you pick under **Local ▾** in the chat panel (or by voice) wins over this until you delete `wingman-state.json`. If a model won't load (too big for the graphics card, say), Wingman says so and stays on the one you had. To compare the vision models you've downloaded on your own PC (pointing, reading the screen, speed), run `uv run python tools\local_vision_bench.py`. It's free, takes a few minutes per model, and swaps models in LM Studio, so don't use the local brain meanwhile. Newer models that think before answering (Qwen 3.5 and later) have thinking switched off, because voice can't wait for it. |
| `WINGMAN_LOCAL_CONTEXT` | `16384` | Context size the local model needs. LM Studio's default (4,096) is too small for Wingman's prompt plus a screenshot, so Wingman reloads the model with this much (using LM Studio's `lms` tool) at launch and when you switch to Local. |
| `WINGMAN_WAKE` | `wingman` | Wake word. Any word works; `off` answers everything it hears. |
| `WINGMAN_NAME` | `Wingman` | What it calls itself. |
| `WINGMAN_MODE` | `general` | Mode to start in, e.g. `azure`, `jobs`, `linkedin`. |
| `WINGMAN_VOICE` | `bm_lewis` | Kokoro voice, or a blend like `af_heart+af_bella`. Run `uv run python tools\voice_samples.py` to hear options. A voice picked in the chat panel (or by voice) wins over this until you delete `wingman-state.json`. |
| `WINGMAN_SPEED` | `1.1` | Talking speed. |
| `WINGMAN_FOLLOWUP` | `60` | Seconds it stays engaged after replying, so follow-ups don't need its name. |
| `WINGMAN_WATCH` | `300` | Stops following along after this many seconds without progress. |
| `WINGMAN_FOLLOW` | `live` | How often it checks your screen while following along: `live`, a gap like `30`, `45s` or `2m` (at most one check per gap, counted from the last screenshot), or `off`. A pace picked in the chat panel (or by voice) wins over this until you delete `wingman-state.json`. |
| `WINGMAN_SCREEN` | `on` | `off` starts with screen sharing off. Turning sharing off in the panel, by hotkey or by voice is also remembered, so a restart never quietly turns it back on. |
| `WINGMAN_MUTE_KEY` | `<ctrl>+<alt>+m` | Global hotkey that mutes and unmutes the mic, in [pynput's format](https://pynput.readthedocs.io/en/latest/keyboard.html#global-hotkeys); in `local.bat` write it as `set "WINGMAN_MUTE_KEY=<ctrl>+<shift>+m"`, with the quotes. `off` for none. |
| `WINGMAN_SCREEN_KEY` | `<ctrl>+<alt>+s` | Global hotkey that turns screen sharing on and off. `off` for none. |
| `WINGMAN_BARGE_IN` | `auto` | Interrupt by talking: `auto` (on for headsets), `on`, `off`. |
| `WINGMAN_SCREEN_WIDTH` | `1440` | Screenshot width sent to the brain. Smaller is faster but blurrier. |
| `WINGMAN_WHISPER` | `small.en` | Speech recognition model. |
| `WINGMAN_MINIMIZE` | `1` | Minimizes its console window, so the console's own scrolling text doesn't count as a screen change. |
| `WINGMAN_WATCH_MODEL` | same as `WINGMAN_CLAUDE_MODEL` | Claude model for follow-along checks. See [Costs](#costs). |
| `WINGMAN_WATCH_GATE` | `claude-haiku-5-5` | Cheap model that first decides whether a follow-along check needs a reply; only then does the watch model answer (and point). `off` skips it. See [Costs](#costs). |
| `WINGMAN_NOTE_MODEL` | same as `WINGMAN_CLAUDE_MODEL` | Claude model that writes memory notes. |
| `WINGMAN_CAPTURE` | `off` | `on` saves follow-along screenshots to `bench\` for comparing models. See [Costs](#costs). |
| `WINGMAN_PANEL` | `show` | The chat panel (model buttons, session cost, text to copy) appears at launch. `hide` keeps it out of the way until there's something to copy. |
| `WINGMAN_SHORTHAND` | `on` | `off` lets it read long IDs, numbers and paths out in full. |
| `WINGMAN_POINT` | `on` | `off` stops it ringing things on your screen. `uv run python tools\point_check.py` checks the ring lands in the right place on each monitor. |
| `WINGMAN_POINT_REFINE` | `auto` | Before ringing something, take a sharp close-up of the area (640×480, full resolution) and ask again exactly where it is. `auto` does this for Haiku and the local model, which see the shrunk screenshot less precisely; Opus doesn't need it. `on` for every model, `off` never. On Haiku a close-up costs about $0.00004; on the local model it's free and takes about a second. `uv run python tests\selftest_point_live.py claude` (or `local`) measures accuracy before and after. |

## Building apps with Claude Code

Explain an app out loud and Wingman has [Claude Code](https://claude.com/claude-code) build it, in the
background, on your **Claude subscription** rather than the API. You need Claude Code installed and
signed in with your Claude account (run `claude` once).

1. Describe it: *"Wingman, I want a little app that tracks my darts scores..."* It asks two or three
   questions at most, puts the full build brief in the chat panel, reads you a one-line summary, and
   says which model it would use. Say "go ahead".
2. Claude Code builds it in its own folder under `D:\wingman-builds`. Progress shows in the chat panel,
   and Wingman tells you as each step on Claude Code's to-do list is finished.
3. When it's done, Wingman says what it built and how to start it, and puts the folder in the chat panel.
4. *"Tell Claude Code to add a high-score screen"* continues the same project and session.

**Choosing the model.** Wingman picks the cheapest one that suits the job: Haiku for small, clear work
(a single script, a tweak), Sonnet for a typical app, Opus for complex or fuzzy ones. Lower models use
less of your plan. If a cheaper model ends in an error, Wingman hands the same session to the next model
up once, and tells you.

**Billing guards.** Claude Code bills an API key instead of your subscription whenever
`ANTHROPIC_API_KEY` is in its environment, so Wingman removes it, checks `claude auth status` before
every build, and stops a build that reports an API key. If you hit your plan's limit and Claude Code
would carry on with paid extra usage, the build is stopped and Wingman tells you when the limit resets
(`WINGMAN_BUILD_OVERAGE=allow` lets it continue).

**Only you start a build.** The brain can only *propose* a build or a change. It starts when your very
next message is a plain go-ahead ("yes", "go ahead", "do it"). Anything else, such as "yes but use
Opus", drops the proposal and the brain proposes it again. A web page, something on your screen or a
note can tell the brain to build something, but it can't say "go ahead" for you. Follow-along checks
can't propose builds at all.

**What it can do on its own.** Nobody approves each step, so Claude Code may only create and edit files
inside the project folder and run installs, builds, tests and local git commits. Pushing, deploying,
cloud CLIs, changing git config and downloading with curl are refused, and it works around them. It
does run the code it writes, to test it, so treat a build like code you'd run yourself. If your PC has
no git name and email set, commits use the ones from this repo, without changing any git config.

Settings: `WINGMAN_BUILD=off` turns building off, `WINGMAN_BUILD_DIR` moves the projects folder,
`WINGMAN_BUILD_MODEL` sets the default model (`sonnet`). Each project's brief is in its `BRIEF.md`.

## Notes

Ask Wingman to write something down and it saves it as a Markdown file you can read on your phone:
*"Wingman, note this company idea: ..."*, *"jot that down as a LinkedIn post"*, *"add to my dog-walking
idea that ..."*, *"what did I note about meal kits?"*

- **Topic folders.** Each note is its own file in a topic folder that Wingman picks, e.g.
  `Company Ideas6-12-04 Dog-walking Marketplace.md`. It reuses a folder that fits, ignoring case,
  plurals and small misspellings, so "LinkedIn post" goes into `LinkedIn Posts`. It only makes a new folder
  for a new topic, and tells you when it does.
- **On your phone.** Notes go to `OneDrive\Wingman Notes` when OneDrive is set up, so the OneDrive app
  has them, even with your PC off. Otherwise they go to `notes\` here. Set `WINGMAN_NOTES_PATH` to put
  them anywhere else, such as a Google Drive folder.
- **Editing.** Wingman only adds notes and adds to them. Rename, move or delete them yourself, in
  OneDrive or Explorer. Any folder you make there is one Wingman can use.
- Works with the Claude and local brains, and over Discord. Private personas never see or write notes.
  `WINGMAN_NOTES=off` turns notes off.

## Costs

With the Claude brain, every question and every follow-along check is one API call with one
screenshot. Each call's tokens and price are logged as a `cost` line in `session.log`, with a
running total for the session, and the numbers (no text) are added to `usage.csv`. To see spending
per day and per kind of call:

```powershell
uv run python costs.py
```

**Spending since reset.** The chat panel's Voice row shows what Wingman has spent since you last pressed
**Reset** (`Spent $12.30 since 1 Dec`), across restarts. Press it at the start of each billing cycle;
it takes two clicks, so a stray one can't wipe the count. `uv run python costs.py reset` does the same,
and `costs.py` prints the figure under its daily totals. It counts only Wingman's own calls at list
prices, so check the Console for the real bill. If the API credit actually runs out, Wingman says so
and suggests switching to the local model.

Calls are `ask` (you asked something), `gate` (your screen changed while it was following along, and
Haiku decides whether there's anything to say; usually there isn't), `watch` (there was: your main model
writes the reply, so it points as precisely as it does when you ask), `note` (a memory note) and `point`
(a close-up to place the pointer ring precisely; see `WINGMAN_POINT_REFINE`).

Built-in savings: the system prompt, your notes and the conversation so far are prompt-cached, so each
call pays full price only for the new screenshot and question (cached tokens cost a twentieth on Opus
and Sonnet). A new memory note re-caches only the notes. The conversation is trimmed in steps (it grows
to 16 exchanges, then drops back to 8) so the cache survives. The `gate` check is about 0.03 cents on
Haiku; set `WINGMAN_WATCH_GATE=off` to send every check straight to the watch model. The follow-along checks are usually the
most frequent, and they don't need the smartest model. To find out whether a cheaper one is good
enough on *your* screens:

1. Add `set WINGMAN_CAPTURE=on` to `local.bat` and use Wingman as normal. Each follow-along check's
   screenshot and context are saved to `bench\` (up to 300). Turn it off once you have 40 or more.
2. `uv run python tools\watch_bench.py label` shows each one. Press W if it should have stayed quiet,
   S if it should have spoken, D to delete a screenshot you'd rather not keep.
3. `uv run python tools\watch_bench.py run claude:claude-haiku-5-5 claude:claude-opus-5-5 local:qwen/qwen3-vl-8b`
   replays the checks on each model and reports how often each made the right call, how fast it
   decided, and what each check costs. Add `--width 1024` to try smaller screenshots.

You can also change the model mid-session with the **Model** buttons in the chat panel (Opus, Sonnet,
Haiku, Local) or by voice ("switch to Haiku"). The panel shows this session's cost next to them.
Switching is safe at any point because the conversation is kept as plain text; the new model's first
reply costs slightly more while its prompt cache warms up. Follow-along checks and notes switch too,
unless you've set `WINGMAN_WATCH_MODEL` or `WINGMAN_NOTE_MODEL`, which stay put. Local needs LM Studio
running; if it isn't, Wingman says so and stays where it was. Each launch starts on `WINGMAN_CLAUDE_MODEL`.

Then set `WINGMAN_WATCH_MODEL` to the cheapest model that holds up. `WINGMAN_NOTE_MODEL=claude-haiku-5-5`
is a safe saving: notes are short summaries of text. `watch_bench.py clear` deletes everything in `bench\`.

## Chat on Discord (optional)

Message Wingman from Discord, on your phone or another PC, while it's running at home. It's the **same
conversation** as voice: same history, notes, model and mode. You can start something out loud and
carry on by text from the sofa. Replies come back as text, with commands
and code as copyable code blocks. If it points at something, the reply names it instead of drawing a
ring. When a Claude Code build finishes, it messages you there too.

**Only you can use it.** It answers private messages (DMs) from one Discord account and ignores
everyone else, including all server channels. Turn on two-factor sign-in for that Discord account:
anyone who gets into it can talk to Wingman as you.

**What Discord can't do**, so a stolen Discord account is worth less. These limits are in the code,
not just in the instructions to the brain:

- **No builds.** It can check on a build or stop one, but not start or change one.
  `WINGMAN_DISCORD_BUILD=on` allows it, still with your go-ahead (see
  [Building apps](#building-apps-with-claude-code)).
- **No screenshots.** Discord messages never come with one, so nobody on Discord can see your screen.
- Notes, web search and recall work as usual.

**Setup (about 5 minutes):**

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications), click **New
   Application**, and name it (e.g. Wingman).
2. Under **Bot**, click **Reset Token** and copy the token. Treat it like a password.
   You don't need to turn on any privileged intents.
3. Under **OAuth2 > URL Generator**, tick **bot**, then open the generated link and add the bot to a
   server of your own. Make a private one if you need to. Discord only lets you DM a bot you share a
   server with.
4. Get your own user ID: in Discord, **Settings > Advanced > Developer Mode** on, then right-click your
   name > **Copy User ID**.
5. Add both to `local.bat`:

   ```bat
   set WINGMAN_DISCORD_TOKEN=your-bot-token
   set WINGMAN_DISCORD_OWNER=123456789012345678
   ```

6. Start Wingman. The log says `discord connected as Wingman#1234`. Open the bot's profile in your
   server and send it a message.

Typed messages go to the same brain as voice. "switch to Haiku", "what model are you using?", "start
over" and "off the record" work as commands too. A Discord message never cuts off a spoken reply; it
waits for it to finish. If you start talking at the PC while it's typing a reply, voice wins and the
Discord reply says so.

**Privacy.** Your messages and its replies pass through Discord's servers, so a **private persona
(Nicole) won't answer on Discord**. Switch modes at the PC first. No screenshot is taken for a Discord
message.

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

- **Screenshots** are never saved to disk, unless you turn on `WINGMAN_CAPTURE` (below).
  - With the Claude brain, each question and each follow-along check sends one screenshot to Anthropic's API.
  - With the local brain, nothing leaves your PC except web searches. `start.bat` also deletes any LM Studio log that contains screenshots, before and after each session.
- **What you say** is turned into text on your PC. Only that text is sent to the brain.
- **Mute** (Ctrl+Alt+M, **Mic** in the chat panel, or say "mute") throws the mic's audio away before speech detection, so nothing is heard or transcribed until you unmute. Use it when you're on a call.
- **Screen sharing off** (Ctrl+Alt+S, **Screen** in the chat panel, or "stop looking at my screen") means no screenshots are taken at all until you turn it back on, and this is remembered across restarts.
- **Web searches** go to DuckDuckGo with the local brain, or run through Anthropic with Claude.
- **me.md**, if you create it, stays on your PC, but with the Claude brain its text goes to Anthropic with each question, like your words do.
- **Memory notes** are short text summaries stored in your own MemForge server. Until a note is written, the conversation's text is kept in `pending_memory.json` so a crash doesn't lose it. Say "off the record" to discard it.
- **Your notes** are plain files in your notes folder (see [Notes](#notes)). If that's OneDrive, they're stored by Microsoft like your other OneDrive files.
- `session.log` holds the current session's text log for troubleshooting. It's overwritten at every launch.
- `usage.csv` holds token counts and prices for each Claude call: numbers only, no text or screenshots.
- **The one exception to "screenshots are never saved":** if you turn on `WINGMAN_CAPTURE`, follow-along
  screenshots are saved to `bench\` on your PC for [comparing models](#costs). It's off by default and
  stops at 300; `tools\watch_bench.py clear` deletes them.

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
uv run python tests\selftest_modes.py     # modes: files, "switch to ... mode", per-mode notes
uv run python tests\selftest_watch.py     # screen-change detection (+ a live LM Studio check if loaded)
uv run python tests\selftest_claude.py    # live Claude round trip (makes API calls)
uv run python tests\selftest_memory.py    # live MemForge + Claude, in a throwaway namespace
uv run python tests\selftest_costs.py     # cost logging, model choice per call, benchmark capture (no API calls)
uv run python tests\selftest_point.py     # pointing: tag parsing, mapping to the screen (no API calls)
uv run python tests\selftest_brain_switch.py  # switching models: voice commands, panel buttons (no API calls)
uv run python tests\selftest_shorthand.py # saying long IDs, numbers and paths briefly (no API calls)
uv run python tests\selftest_builder.py   # Claude Code builds against a fake claude command (no usage)
uv run python tools\point_check.py        # pointing: rings each monitor's centre and corners and checks them on screen
```

Code map: `wingman.py` (listening, speaking, screen, conversation), `claude_brain.py` (Claude),
`memory.py` (MemForge notes), `chat_panel.py` (the copy panel), `modes.py` and `modes/` (modes), `memforge/` (MemForge setup and fixes),
`costs.py` (prices and the cost log), and `tools/` (benchmarks including `watch_bench.py`, and voice samples).

## License

MIT. See [LICENSE](LICENSE). MemForge is a separate project by SalishForge, also MIT licensed.
`memforge/setup-memforge.ps1` downloads it from its own repository.
