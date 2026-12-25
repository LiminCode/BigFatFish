# BigFatFish

**English** · [简体中文](README.zh-CN.md)

**A desktop pet for people who live in Claude Code.** Every Claude Code conversation you open gets its own little
fish on the desktop. The label over its head shows the conversation's title and state. The fish works while the
conversation works, calls you back when one is waiting, and one click takes you back to that conversation.
A **session board** lists every conversation you have, open or not, so you can wrap them up. A **config
panorama** draws everything AI-related on the machine as one map.

<p align="center"><img src="docs/images/readme/fish-en.png" alt="The big fish and four session fish, each with a label showing the conversation title and state" width="100%"></p>

BigFatFish started as a fork of [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop)
(`main@ee699c7`, 2026-10-06), a desktop pet built for DeepSeek Harness. It is now developed on its own around
Claude Code. The pet itself (animations, play, menus, settings) is still there. See
[Relationship to upstream](#relationship-to-upstream).

> **Status:** runs from source, developed and tested on Windows 11. There are no installers or releases.

**Contents:** [Quick start](#quick-start) · [Features](#features) · [Known limitations](#known-limitations) ·
[Privacy and data](#privacy-and-data) · [Removed from upstream](#removed-from-upstream) ·
[Relationship to upstream](#relationship-to-upstream) · [For contributors](#for-contributors)

## Quick start

You need Windows, Python 3.10 or newer, and Claude Code.

```powershell
git clone https://github.com/LiminCode/BigFatFish.git
cd BigFatFish
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

1. Double-click `run.bat`. The program shows up as **BigFish** in Task Manager and the taskbar.
2. Right-click the fish → **Agent link** → tick **Claude Code**. If you also use Claude Code inside WSL, tick
   **Claude Code (WSL)**. The fish adds a few hooks to `~/.claude/settings.json`.
3. Open a new Claude Code conversation and ask something. A fish for it appears on the desktop.

To use Claude for the pet's own chat: right-click the fish → **Config panorama**, click the tile of the model
service in use → **Settings**. Set the API URL (under Advanced) to `https://api.anthropic.com`, the model to a
Claude model such as `claude-sonnet-5`, then paste an API key and save.

To change the interface language (中文 / English): **Config panorama** → **Big Fat Fish settings** →
**Language, window and system**.

## Features

### At a glance

| You want to… | Use | Where |
|---|---|---|
| See what every running conversation is doing | [Session fish](#session-fish-one-fish-per-claude-code-conversation) | On the desktop |
| Be pulled back when one is waiting for you | [Getting you back](#getting-you-back) | Config panorama → Session sounds |
| Clear out old conversations | [Session board](#session-board-every-conversation-on-one-page) | Right-click → Session board |
| See and change everything AI-related on the machine | [Config panorama](#config-panorama-everything-ai-related-on-one-map) | Right-click → Config panorama |
| See usage and the conversations that need you at the top of the screen, and open the session board | [Dynamic island](#dynamic-island) | Top of the screen |
| Get Windows notifications you can click through | [Notifications](#notifications) | Config panorama → Notifications |
| Catch up on work: tickets, PRs, Slack | [Work side](#work-side-briefing-slack-watch-notes) | Right-click → Daily Briefing / Slack Watch / Work notes |
| Jot things down and remember them | [Personal side](#personal-side-briefing-quick-capture-review-memory) | Right-click → Personal Assistant |
| Listen instead of read | [Reading aloud](#reading-aloud) | Config panorama → Speech; right-click → Long text to speech |

### Session fish: one fish per Claude Code conversation

- **One fish per open conversation**, on Windows and in WSL. The fish are half the size of the big fish.
- **The label over its head** reads "title · state". The states are *Working* (light green), *Needs OK* (waiting for
  a tool approval), *Your turn* (sky blue: Claude spoke last and you haven't replied), *Napping* and *Frozen* (grey:
  the conversation was open in the last few days but its process is gone).
- ***Your turn* lasts until you reply.** Jumping there to look doesn't clear it; it only stops the spoken reminder. It
  is restored from the transcript after the fish restarts.
- **A gold laurel** marks conversations running the models you pick (Config panorama → Session fish).
- **It follows the conversation:** the fish works while the conversation works, celebrates when a turn ends and waits
  for you. If Claude Code is killed, the fish notices within 60 seconds.
- **Click a fish for its detail card:** where it was opened (VS Code extension, Claude Desktop, terminal, WSL),
  state, model and effort, how long it has been running, context usage, your last question, the folder and Git
  branch, and buttons to jump, open the folder or copy the resume command.
- **Jump back to the conversation:** VS Code brings the right window forward and opens that conversation, Claude
  Desktop opens the session directly, and Windows Terminal selects the tab by title. When none of those works, the
  fish copies `claude --resume <id>`.
- **Rally** and **line up:** right-click the big fish to gather every small fish around it, or in a row by state.

<p align="center"><img src="docs/images/readme/fish-en.png" alt="The big fish and four session fish, each with a label showing the conversation title and state" width="100%"></p>

<p align="center"><img src="docs/images/readme/session-card-en.png" alt="Detail card of a session fish" width="380"></p>

### Getting you back

A label only helps if you are looking. Both of these are off by default; turn them on in the config panorama under
**Session sounds**.

- **Say it when a conversation is waiting:** Claude finished or stopped for approval, and you aren't looking (another
  window in front, or no keyboard or mouse input for half a minute). Within seconds, one spoken sentence names the
  conversation. Once per wait; silent in Do Not Disturb, full screen, or while the fish is hidden.
- **Next one:** the moment you send a prompt to one conversation, a bubble names the conversation that has waited
  longest and for how long. Click it to jump there.
- **Session sounds:** separate sounds for start, approval, done and error.
- **Choose the voice** (config panorama → **Speech**): the free Edge voice (default, with its voice, rate, pitch and
  volume) or MiniMax (paid, more natural in Chinese). If MiniMax fails, Edge reads the sentence instead. Each source
  has its own tile on the map, green only after a real test synthesis has worked.

<p align="center"><img src="docs/images/readme/next-en.png" alt="A bubble from the big fish naming the next waiting conversation" width="720"></p>

### Session board: every conversation on one page

The fish show what is running right now. The session board answers a different question: which conversations do
I still have open, and which ones should I have wrapped up long ago? Right-click the fish (or the tray icon) →
**Session board**. It opens in its own app window (Chrome, or Edge if Chrome is missing) with no tab bar or
address bar, so you can leave it on a screen. The window remembers its position and size.

- **One row per conversation from the last 90 days**, on Windows and in WSL, including ones whose process is gone.
  A row is the conversation's transcript, not a process or an editor tab, so you can reopen it at any time.
- **Columns by who has to act and how long it has been quiet:** *Waiting on you* (needs an approval or a reply, a
  parked item came due, or it is marked working but has been silent for 15 minutes), *Running*, *Favourites*,
  *Last 3 days*, *This week*, *Quiet for over 7 days*, and the folded *Parked* and *Done*.
- **What needs you lights up:** waiting rows breathe, running rows have a light moving round the border, and the one
  that has waited longest is marked **Next**. **Next ↓** at the top scrolls to it.
- **Each row** shows the title, your last question and Claude's last reply, where it was opened, Windows or WSL, the
  current phase, and whether an editor tab still points at it.
- **Sort them out on the page:** *Open*, *Done*, *Park* (until tomorrow, 3 days or a week), *+ Next step* (one line
  about what to do next) and *Favourite*. *Done* and *Park* also send that
  conversation's fish away. These are marks only and never touch the conversation; use it again and the mark is
  dropped.
- **Find things:** search covers titles, questions and replies; topic chips group by ticket, workspace or folder; a
  filter bar narrows by source, system, state and tab. A light / dark switch applies to this page only.

<p align="center"><img src="docs/images/readme/board-en.png" alt="Session board with waiting, running and favourite conversations" width="100%"></p>

### Config panorama: everything AI-related on one map

Right-click the fish → **Config panorama** (also a button on the island's connection panel, or
`python -m pet.panorama`). The fish probes everything AI-related on this machine and draws it as one map in your
browser: its own `config.json`, the keychain, the Windows and WSL copies of `~/.claude`, your knowledge-base
clones, Claude connectors, and the Antigravity and Gemini apps.

- **Two account bands × two tiers:** personal and work side by side, cloud on top and this machine below. A line
  between two tiles means "this uses that", and how it is drawn tells you its state: flowing works, blinking amber
  needs attention, red and broken is broken, grey dotted can't be detected, faint is off.
- **Click a tile** for its details: accounts, models, hooks, the managed block in `CLAUDE.md`, project memory,
  plugins and MCP servers, where each feature writes, and its last 12 runs. Listed files open read-only, and the
  memory overview compares the memories on both sides.
- **Needs attention:** a list of what is wrong, some items with a *Repair* button.
- **It is the settings console** for the AI features (model services, chat, briefings, Slack watch, work notes, the
  personal assistant, quick capture, vault sync, speech, memory distill, the Claude Code link, session fish) and for a
  growing part of the rest: notifications, the dynamic island, the spoken time, desktop layout, language and window.
  What the fish itself does (animations, click feedback, menus) is still in the settings window. A setting is edited in
  exactly one place, and saving applies it without a restart.
- The page talks only to a server inside the fish that listens only on `127.0.0.1`; reading or changing data needs
  a token the fish hands to the page. It loads nothing from the internet, and secrets on the map show only their last
  4 characters.

<p align="center"><img src="docs/images/readme/panorama-en.png" alt="Config panorama: personal and work accounts, cloud and this machine, connected by lines that show state" width="100%"></p>

**Timeline and vault sync.** Your Markdown knowledge base can sync itself with GitHub on a schedule (off by
default): it commits, pulls and pushes, and never picks a side in a conflict. The **Timeline** page shows what ran,
when, how long it took and what it pushed, together with commits made by others.

<p align="center"><img src="docs/images/readme/timeline-en.png" alt="Timeline of scheduled jobs and vault syncs" width="720"></p>

### Dynamic island

A capsule at the top of the screen. Click it to expand the card.

- Session counts on the capsule ("1 working · 1 to answer · 1 waiting"), a green or red API connection icon,
  and buttons for the work briefing, the personal assistant, the message log, the session board and the config
  panorama.
- **The card** lists the conversations that need you and the **message log** (every notification bubble the fish has
  shown; click a row to go back to that conversation).
- **Today's usage:** the token count of all Claude Code conversations today, read from local files, with the Windows
  account and the one inside WSL side by side. Click it for a **7-day dashboard**: tokens and messages sent per
  account, when you started and stopped working, and focus time.
- Two looks: the original dark capsule, or Metro tiles.

<p align="center">
  <img src="docs/images/readme/island-en.png" alt="Dynamic island card with sessions and the message log" width="49%">
  <img src="docs/images/readme/dashboard-en.png" alt="7-day usage dashboard" width="44%">
</p>

### Notifications

- The fish reads Windows notifications through the official `UserNotificationListener` API.
- **Its own pop-ups**, Windows Phone / Metro style, in the corner and on the monitor you choose. Several stay on
  screen at once, for anywhere from a few seconds to "until I close it".
- **Stacking by source:** Slack notifications stack by channel, Chrome notifications by site and other apps by app.
  Click a stack to expand it, then click the message you want.
- **Clicking jumps straight to the source:** Slack opens that message, and Chrome hands the click back to the page.
- No pop-ups while you are in a full-screen app or Do Not Disturb is on.
- Pop-ups are off by default; turn them on in the config panorama under **Notifications**.

<p align="center"><img src="docs/images/readme/toasts-en.png" alt="Notification pop-ups: a collapsed Slack stack, the same stack expanded, and a Chrome notification" width="100%"></p>

### Work side: briefing, Slack watch, notes

These run in the Claude Code account signed in inside WSL, with read-only tools only. Each opens as a page in your
browser; its settings, prompts, model and schedule are in the config panorama.

- **Work briefing:** on workdays, reads your sprint, Jira, pull requests, Slack, calendar and (optionally) email and
  writes a briefing. A one-line summary pops up in a bubble. On the page you can filter by priority, bugs and
  updates, tick off what you have handled, and see exactly how it was generated.
- **Slack watch:** while you are at the computer, every 15 minutes it checks for anything waiting on you. You can
  open, snooze or finish each item.
- **Work notes:** paste a Slack or Jira link or a snippet. Claude reads it, summarizes it and sets a reminder.
  Notes are saved as Markdown.

<p align="center"><img src="docs/images/readme/briefing-en.png" alt="Work briefing page with sections, priorities and filters" width="100%"></p>

<p align="center"><img src="docs/images/readme/notes-en.png" alt="Work notes page: list on the left, summary and actions on the right" width="720"></p>

### Personal side: briefing, quick capture, review, memory

These use the fish's own Claude with your API key and a local clone of your Markdown knowledge base.

- **Personal briefing** (person icon on the island).
- **Quick capture:** at the top of that page, type a thought, paste a link or a screenshot. Each capture is one file
  in the inbox, pushed with git; a couple of minutes later Claude files it into your learning notes.
- **Review:** due notes come back one card at a time. Recall first, then reveal, then say whether you remembered;
  the next date follows from that. A reminder appears once a day.
- **Session memory distill:** pulls what you said in Claude Code (decisions, preferences, corrections) out of the
  transcripts, and once a day turns it into proposals. You accept, edit or reject each one; accepted ones go into a
  managed block of `~/.claude/CLAUDE.md` and your project memory, so later sessions follow them.

<p align="center"><img src="docs/images/readme/review-en.png" alt="Review card with the answer revealed and three choices" width="640"></p>

<p align="center"><img src="docs/images/readme/distill-en.png" alt="Session memory distill flow page" width="60%"></p>

### Reading aloud

Turn text into MP3 and listen in the browser (MiniMax, needs a key). Every review card has a *Read aloud* button.
Put `.md` or `.txt` files into the reading folder's `inbox` and the reading page turns them into audio. It shows the
length and estimated price first and asks before anything over $0.20. The fish clears its own review audio; it never
deletes anything in your reading folder.

**Long text to speech** has its own page (right-click menu, or the button at the top of the reading page), for text
you just want as a file: paste any length, pick a MiniMax model, a voice and a folder, and it is split into parts,
synthesized and joined into one mp3. It shows the number of parts and the estimated price before you start and a
progress bar while it runs; when it is done, the page states how many characters MiniMax actually billed and what that
costs.

<p align="center">
  <img src="docs/images/readme/reading-en.png" alt="Reading page: inbox files with length and estimated price, and the audio library" width="48%">
  <img src="docs/images/readme/reading-paste-en.png" alt="Long text to speech: the text, its length, parts and estimated price, model, voice and folder" width="48%">
</p>

### Chat with Claude

- **Claude channel:** the pet's chat can talk to the Anthropic Messages API directly (official SDK), alongside the
  original OpenAI-compatible channel. Replies stream, and you can set the effort level. "Test connection" doesn't spend output tokens.
- Replies are rendered as Markdown. You can paste or drop images and files into the input box. Each message carries
  its send time, so the model knows how long you were away.
- **GitHub connector** (off by default): read-only questions about repositories, commits, issues and PRs.

### Everything else

- **Multiple monitors:** drag a fish to any screen. It stays there after a restart.
- **Launchers** in the right-click menu: VS Code workspaces (open and recent), Claude Desktop, Claude Code (WSL),
  and YouTube Music.
- **Metro-style settings** with a *Save* button (`Ctrl+S`) that applies changes without closing the window.
- **Animated GIF / WebP** in bubbles. Images, lines and pop-ups are drawn without repeats until every item has
  appeared once.
- **Custom tray icon** and island icon, and five color schemes for the detail card.
- **Your own characters:** the [prompt recipes](prompts/README.md) and the
  [asset pipeline](tools/asset_pipeline/README.md) turn green-screen video into a character package (see
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for their terms).
- Everything from upstream that still applies: animations, throwing and edge play, self-talk bubbles, the
  hourly voice chime, lyrics, to-do reminders, and the configurable right-click menu.

## Known limitations

- **Windows only** for everything added here; only tested on Windows 11. macOS and Linux were never tested.
- **Jumping** to a VS Code conversation brings the right window forward, but the program cannot confirm from the
  outside that the right tab was selected. VS Code asks for confirmation the first time.
- **Multiple monitors:** a thrown fish stays on its own screen. Dropping files to feed the fish only works on the
  primary screen. Mixed display scaling has not been tested.
- **Today's usage** reads the WSL account over the `\\wsl.localhost` share, so it only counts distros that are
  already running (it never starts one); while a distro is down the slot shows `WSL --` and retries a minute later.
- **Claude Code's internal formats:** the detail card, recent conversations, usage and memory distill read Claude
  Code's transcripts and running-session list. These are not public interfaces, so a Claude Code update can break
  them. When that happens the affected item stays empty and nothing else is affected.
- **Notifications:** if you turn Windows notifications off globally, Windows drops them and the fish gets nothing.
  Turn off the banners per app instead.
- **Work briefing, Slack watch and work notes** need WSL with Claude Code signed in, and the connectors for the
  sources you want.

## Privacy and data

- **Prompts are never written to disk by the hooks.** They record only the session ID, state, tool name, project,
  title and path. "Last question" on the detail card is read when you open it and kept in memory.
- **Recent conversations, today's usage and notifications** are read from local files and APIs. None of them goes
  online.
- **Spoken reminders** (off by default) send the conversation's title to the speech service (edge-tts or MiniMax).
  **Reading aloud** sends the text of the note, file or pasted text to MiniMax.
- **The session board** keeps your marks (done, parked until, next step) in `session-board.json` in the data
  folder: session IDs, times, favourites, your next-step lines and a 12-character hash of the last question, never the text.
- **The config panorama** changes things only when you ask it to (saving a setting, repairing hooks, syncing). It is
  meant for you and is not redacted: account emails, machine names and memory names appear on it, and the file viewer
  shows settings files as they are (never the keychain or login files). Don't share the page or its offline snapshot
  (`%APPDATA%\big-fat-fish\panorama\panorama.html`).
- **The work briefing, Slack watch and work notes** run in your own Claude Code account inside WSL, with read-only
  tools only.
- **The personal briefing, memory distill and capture filing** send excerpts (knowledge-base files, inbox notes, or
  sentences you said) to Anthropic with your API key. The raw candidate pool stays on this machine and out of git.
- The image pool (`assets/big_blue_fat_fish/`) and `raw-material/` contain images collected from the web whose
  sources and licenses were not checked one by one. They are for personal, non-commercial use only. See
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) §6.

## Removed from upstream

| Removed | Why |
|---|---|
| Online updates, installers, release builds, and their CI workflows | They installed upstream's releases. This project runs from source (`run.bat` / `python -m pet`). |
| DeepSeek balance, the Harness launcher and the DSH agent link | This project centers on Claude Code ([ADR 0035](docs/adr/0035-drop-dsh-harness-and-balance.md)). |
| NetEase / QQ Music launchers and the startup disk scan for them | Replaced by YouTube Music. The scan took 3–5 s at every start. Lyrics still work. |
| The status dot on the island capsule | Replaced by the API connection icon and session counts. |
| Screen watching, "interpret this dropped file" and the vision model settings | Not used here ([ADR 0016](docs/adr/0016-drop-screen-watching-and-file-interpret.md)). |
| Quick launch and the tools-and-help menu | Not used here ([ADR 0017](docs/adr/0017-drop-quick-launch-and-tools-help.md)). |

## Relationship to upstream

- Lineage: [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet) →
  [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop) → BigFatFish. Thanks to both authors
  and all upstream contributors.
- Upstream's README (installation, usage guide, animation assets, v4.x changelog):
  [README.md @ ee699c7](https://github.com/MerZlin/dsh-pet-indesktop/blob/ee699c7/README.md). Upstream documents
  that no longer apply here were moved out of this repository; [docs/upstream.md](docs/upstream.md) says where to find them.
- Upstream changes are cherry-picked, not merged (see [docs/upstream.md](docs/upstream.md)).
- The program's system name is `big-fat-fish`: the data folder is `%APPDATA%\big-fat-fish\`, and the keychain
  service and autostart entry use the same name. Data from the old name `dsh-pet-standalone` is migrated on first
  start.
- License: **MIT**, inherited from upstream (see [LICENSE](LICENSE)). Third-party assets and components:
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## For contributors

- [AGENTS.md](AGENTS.md): engineering guide (project shape, change discipline, PR evidence rules).
- [docs/README.md](docs/README.md): the documentation, one page per subsystem (in Chinese), plus decision records
  under [docs/adr/](docs/adr/README.md).
- [docs/development.md](docs/development.md): how to run, test, open and merge a PR (in Chinese).
- [CHANGELOG.md](CHANGELOG.md): user-visible changes, one line each.
- [CONTEXT.md](CONTEXT.md): domain glossary.
- Tests: `python tools/run_tests.py` (every file in its own process, away from your real settings).
- The screenshots in this README come from the real widgets and pages fed with demo data. To regenerate them, run
  `python scripts/capture_readme_shots.py` (desktop; needs the frame sequences a first run of the fish generates,
  or `BFF_FRAMES_ROOT` pointing at a checkout that has them) and `python scripts/capture_readme_pages.py` (browser
  pages).
