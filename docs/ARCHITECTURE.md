# ZETA RAYS OS: Architecture

ZETA RAYS OS is an operating system with its own identity. Under the hood it
relies on proven Linux components (Debian 13 "trixie", Hyprland), but the user
experience is entirely ZETA RAYS: no reference to the base distribution
appears at boot, login, on the desktop, in the terminal, in Settings or in the
documentation.

## Pillars

**AI, Security, Control.** Three native subsystems: ZETA RAYS Intelligence
(ZETA, the local AI assistant), ZETA RAYS Security (the security center)
and a consent layer that keeps the user in charge of every sensitive action.

## Project layout

```
ZETA RAYS/
├── live-build/        configuration used to build the ISO
│   └── config/includes.chroot/
│       ├── usr/lib/zeta/           ZETA RAYS subsystems
│       │   ├── intelligence/       ZETA RAYS Intelligence (AI)
│       │   │   ├── agent/         understanding, actions (cap_*.py), verification, journal
│       │   │   ├── sources/       today's facts: weather, news, web pages
│       │   │   └── providers/      ZETA CORE, Ollama, Colibri (local only)
│       │   ├── system/             apps registry, network, audio, printers...
│       │   ├── ui/                 shared GTK4 pages and menus
│       │   ├── security/           ZETA RAYS Security (audit)
│       │   ├── core/               the ZETA window, ZETA mode, first start, captions bar
│       │   ├── search/             search panel logic and the content index
│       │   ├── monitor/            System Monitor
│       │   └── i18n.py             translations (gettext, domain "zetarays")
│       ├── usr/local/bin/          commands: zeta, zeta-core, zeta-security,
│       │                           zeta-settings, zeta-app, zeta-launcher...
│       ├── usr/libexec/            helpers started by keys, timers and pkexec
│       ├── usr/lib/systemd/user/   user units (index, photos, wake word...)
│       ├── usr/share/zeta/         brand, shell, languages, i18n-data, legal texts
│       └── etc/skel/.config/       default user configuration
├── po/                translations (it.po: English source text -> Italian)
├── tools/             asset generators, build and test scripts
├── brand/             ZETA RAYS logo and symbol (SVG)
├── docs/              this documentation
└── build.sh           builds the ISO
```

## Interface

| Part | Component | Role |
|---|---|---|
| Windows | Hyprland (Wayland) | window manager, effects, animations |
| Bar and Dock | Waybar | bottom bar with the Dock and status; the modules refresh on signals (windows, workspaces, volume, network, battery since 5.1), and their timed reads (every 2 minutes to once a day) are only a safety net |
| Launcher | ZETA RAYS app (GTK4) | full-screen app search and launch |
| Login | SDDM (ZETA RAYS theme) | login screen |
| Boot | Plymouth (ZETA RAYS theme) | animated logo at startup |
| Settings | ZETA RAYS app (GTK4/Adwaita) | account, users, appearance, desktop, windows, Dock, notifications, lock screen, fonts, Wi-Fi and network (with the hotspot), firewall and SSH, Bluetooth, phone, printers, displays, sound, keyboard and mouse, power and battery, date and time, language and region, storage, backup (restore points), default apps, photos and calendar, startup applications, software update, about, AI, privacy, screen time, accessibility, ZETA WATCH (pages built on first view; `zeta-settings --help` lists them) |
| Assistant | ZETA RAYS Intelligence | system assistant (text and voice) |
| ZETA | GTK4 + Cairo | AI interface with her particle face; ZETA mode is the same window full screen (`Super + Shift + J`, F11) |
| Title bars | hyprbars (compiled at build time) | close, minimize, maximize on every window; fully opaque in the theme's color, so a moving picture behind a window (ZETA's face, a video) cannot make them shimmer |
| Window guard | `/usr/lib/zeta/hypr/window_guard.lua` | keeps every window inside the screen with its title bar in reach; a window only a pixel or two too large (rounding at fractional scales) is left as it is, so it is never resized again and again |
| Minimized windows | `zeta-windows` | list of open and minimized windows |
| Snap layouts | `zeta-snap` + `window_snap.lua` | halves, thirds, quarters, centered, maximize, restore; a drag by the title bar (hyprbars, patched in hook 0400) or Super + drag against a screen edge snaps with a preview (`zeta-snap preview`, only during the drag) |
| Quick Look | `zeta-quicklook` | instant preview of a file (Space in Files and on the Desktop) |
| Desktop | `zeta-desktop` | files, folders and icons on the wallpaper |
| Search | `zeta-search` | apps, actions, file names, the words inside files (OCR included), answers, questions in plain words: see Search below |
| Appearance | `zeta-appearance` + `zeta-accent` | light/dark theme, text, icons, pointer, scale, transparency level (one value for bar, dock, panels, notifications and terminal: `system/transparency.py`) |
| Apps | `zeta-app` | single app registry: menu, Dock, Desktop, icons, install, uninstall, "where is" |
| Screenshots | `zeta-screenshot` | area, window, screen, screen recording (wf-recorder), annotations (swappy), text (OCR) |
| Clipboard and emoji | `zeta-clipboard` | clipboard history (cliphist, passwords never saved) and emoji picker |
| Notifications | mako + `zeta-dnd` | Do Not Disturb (critical notifications still appear) and recent notifications |
| Photos | `zeta-photos` | photos by month, viewer, optional search by what is in them |
| Live captions | `zeta-captions` + `core/captions_ui.py` | captions of what the computer plays (`Super + C`) |
| On-screen keyboard | `zeta-osk` (wvkbd) | starts by itself on touch screens without a keyboard |
| Hardware check | `zeta-check` + `system/hardware_check.py` | live USB stick only (welcome window, app menu): processor, RAM, disks, graphics, UEFI and Secure Boot, Wi-Fi and sound drivers, how ZETA would answer here (`planner.forecast`); ready, ready with limits or not recommended, with the reasons. Read only, no network. The installer's welcome page (`etc/calamares/modules/welcome.conf`) asks for the same 15 GiB of disk and warns below 8 GB of RAM |

## Search

The five bar panels (launcher, control center, power menu, search, and
clipboard/emoji/notifications) stay resident and hidden in one process,
`zeta-panels`: each keeps its own GApplication, bus name and actions, so
`zeta-panel` shows any of them at once. Their styles only name their own
classes or start at their own window, and `ui/popup.py` reloads every color
provider of the process together. If `zeta-panels` ends, the session starts
each panel on its own.

`Super + S` opens `zeta-search`, a resident panel (`zeta-panel search`). One
field finds apps, settings and actions, files by name (`find` on the home and
external disks, `plocate` elsewhere) and files by the words inside them. The
logic is in `usr/lib/zeta/search/` and is tested without GTK
(`tools/tests/test_search_*.py`).

- **Content index** (`indexer.py`, `zeta-index`): SQLite FTS5 in
  `~/.cache/zeta/index.db` (private), with the text of documents, PDFs, office
  files and images (OCR). Only the user's folders are read; hidden folders,
  caches, `.noindex` folders, `~/.config/zeta/search-exclude` and the paths in
  `/etc/zeta/protected-paths` are never walked or watched.
- **When it runs**: at the first login of a user, while there is no index
  (`zeta-index-first.service`, enabled for every user in
  `/etc/systemd/user/default.target.wants`); every hour
  (`zeta-index.timer` in the user's `~/.config/systemd/user`); as files change
  on AC power (`zeta-index-watch.service`). While the watcher runs, the hourly
  pass skips the walk over every folder for up to 6 hours (`~/.cache/zeta/index-walk`
  marks the last complete pass; a pass that left work for later never skips).
  Always at idle CPU and disk priority, OCR capped per run.
- **First build**: Documents, Desktop and Downloads first, then the other
  folders, images last. Changes are committed every two seconds, so a search
  already finds what has been read. The progress is in
  `~/.cache/zeta/index-state.json` (`progress.py`, written at most once a
  second); the panel shows it as one line ("Reading your files: 1,240 of about
  3,900") and `indexer.status()` gives it to ZETA. `zeta-index --status` prints
  it.
- **Results inside files**: file name, the sentence with the found words in
  bold, the folder, and the page for PDFs. The page comes from the side table
  `pages` (where each page begins in the stored text), filled when a PDF is
  indexed; the PDF is not read again at search time. The schema number is still
  2: an older index gets the table on its next run, 200 PDFs per run on AC power.
- **By meaning** (`semantic.py`, optional model `granite-embedding:278m` from
  Settings › AI): int8 vectors of document pieces in `~/.cache/zeta/semantic.db`
  (private), made by `zeta-semantic` only on AC power with the screen locked;
  the panel and "in my documents" questions fuse word and vector results (see
  docs/AI.md, "Search by meaning").
- **Filters** (`query.py`): `type:pdf kind:image after:2026-01 size:>10M` and the
  chips. **Questions in plain words** (`natural.py`): "pdfs from yesterday",
  "large documents", "videos from last week" become the same filters; the panel
  shows what it understood, files named exactly as typed still come first, and
  a phrase that is not understood stays plain text.
- **Answers** (`answers.py`): arithmetic (its own parser, never `eval`), unit
  conversions (length, weight, temperature, data sizes, speed; no currency:
  that needs the network) and dates ("days until christmas", "what day is 3
  march") are the first row; Enter copies the result.
- **Ask ZETA**: a text of two or more words always ends with a row that sends
  it to ZETA (`zeta-core --ask TEXT`).
- Words of other languages are data: `i18n-data/search-filters.json` (filters
  and plain-word questions) and `search-answers.json` (operators, units, dates).

## ZETA 5.0 modules

ZETA's actions are a closed catalog (`intelligence/agent/capabilities.py`).
Each area of 5.0 adds its own module `agent/cap_<area>.py`, imported with one
line at the end of `capabilities.py`; the words that pick an action are
language data in `usr/share/zeta/i18n-data/` (`agent.json`, `understanding.json`
and one file per area). The logic of each area is pure Python without GTK and
is tested in `tools/tests/test_<area>.py`.

| Actions | Logic | What it does |
|---|---|---|
| `cap_knowledge.py` | `sources/` (`weather.py`, `places.py`, `news.py`, `webpage.py`, `net.py`), `websearch.py` | weather, news, Wikipedia pages, reading a web page |
| `cap_reminders.py` | `reminders.py`, `timeparse.py`, `agenda.py` | reminders, timers, alarms, notes, the day's agenda |
| `cap_calendar.py` | `agenda.py`, `system/photos.py` | events, contacts, photos |
| `cap_documents.py` | `documents.py`, `search/indexer.py` | answers from the user's own files |
| `cap_memory.py` | `memory.py`, `store.py` | what ZETA knows about the user |
| `cap_settings.py`, `cap_system.py` | the back-ends of the Settings pages | settings by voice, system information, web search |
| `cap_texts.py`, `cap_mail.py` | `texts.py`, `maildraft.py` | correct, rewrite, translate, read aloud; email drafts (never sent by ZETA) |
| `cap_undo.py` | `agent/journal.py` | what ZETA did today, and Undo |
| `cap_privacy.py` | `guest.py` | guest mode and its guard on the owner's data |
| `cap_resume.py` | `resume.py` | pick up where you left off, scenes |
| `cap_repair.py` | `repair.py` | explain and repair |
| `cap_phone.py` | `phone.py` | the phone link (KDE Connect, installed when asked) |
| `cap_winapps.py` | `winapps.py` | Windows programs (Wine, installed when asked) |
| `cap_vision.py` | `vision.py` | looking at the screen or a picture (optional model) |
| `cap_captions.py` | `captions.py` | live captions, translated captions |
| `cap_tidy.py` | `tidy.py` | tidying a folder (plan, confirm, undo) |
| `cap_safety.py` | `system/restore_points.py`, `system/battery_limit.py` | restore points, battery charge limit |
| `cap_family.py` | `system/family.py`, `system/screentime.py` | screen time and parental controls (read only) |
| `cap_devices.py` | `system/osk.py`, `system/hotspot.py`, `system/game_mode.py` | on-screen keyboard, hotspot, game mode |
| `cap_netguard.py` | `system/netguard.py` | the network administrator: "am I safe?", devices on the network, open ports, connections, security events, block and unblock an address |
| `cap_terminal.py` | `system/terminal.py`, `system/netguard.py` | the command line: read-only commands answered in the chat, any other command in a terminal window in view after a confirmation, system updates |
| `cap_inbox.py` | `inbox.py`, `maildraft.py` | the mail Thunderbird downloaded: what arrived, read one message, reply (a draft) |
| `cap_ui.py` | `system/ui.py`, `reading.py` | hands in the other apps over the accessibility bus: press a button, fill a field, list what can be pressed, press a key |
| (ZETA uses the computer, 6.0) | `system/computer_io.py`, `libexec/zeta-drive-hud`, `libexec/zeta-pointer` (C, built by hook 0410) | the eyes and hands of a session: numbered controls of the window in front, a picture only when needed, the accessibility bus first, the pointer and held keys (zeta-pointer: Wayland virtual pointer and keyboard, real drag, hold and release, middle and multiple clicks) only in Drive; ink and the countdown pill (Cancel / Now) on the overlay; Esc twice stops, the user's mouse or keys pause; binds, watcher, overlay and zeta-pointer live only during a session |

Added by the 5.1 update (the system version stays 5.0; the Debian packages are 5.1):

| Actions | Logic | What it does |
|---|---|---|
| `cap_compute.py` (6.0, was `cap_answers.py`) | `search/answers.py`, `calc/`, `sources/rates.py` | exact answers without the model: sums, percentages, VAT, tips, units, dates and time zones, number words, roman numerals, dice, passwords, ECB exchange rates, school physics, algebra (SymPy in a separate process) |
| `cap_media.py` | MPRIS over `busctl`, ZETA's own `mpv` | what is playing, play my music (optionally by mood, from folder and file names), the player's own volume; pause and resume also reach ZETA's mpv |
| `cap_shutdown.py` | `timeparse.py`, transient user timers (`systemd-run --user`) | shut down at a set time or after a delay (confirmed, warning one minute before), cancel it, when it will happen |
| `cap_airplane.py` | `rfkill`, `nmcli` | airplane mode on and off (Undo turns back on exactly the radios that were on), its state |
| `cap_archives.py` | `bsdtar`, `zip`/`unzip`, `7z` | compress a file or folder, extract an archive into a new folder, list what an archive holds |
| `cap_voice.py` | `speech.py` | ZETA's own voice by voice: speed, volume, which voice (the same values as Settings › AI › Voice) |
| `cap_docsearch.py` | `search_files` (`capabilities.py`), `documents.py` and the content index | "where did I put the insurance letter?": files by name and by content in one list |
| `cap_extras.py` | `system/release.py`, `system/wallpapers.py`, `timeparse.py` | small everyday requests: press the Tab key, a pasta timer, is there an update, brighter, which version, the next wallpaper |
| `cap_learn.py` | `memory.py`, `store.py` (table `corrections`) | learning from a correction said right after a command ("no, I meant the Work folder") |
| `cap_rules.py` | `rules.py` | rules said by voice and run by events ("when I connect the headphones, set the volume to 30%") |
| `cap_routines.py` | `routines.py` | the morning routine ZETA proposes at login, made into a scene |
| `cap_snap.py` | `zeta-snap`, `/usr/lib/zeta/hypr/window_snap.lua` | windows placed by voice: left, right, corners, center, two apps side by side |
| `cap_record.py` | `zeta-screenshot` | screen recording by voice: start, stop |
| `cap_recent.py` | (none) | open the latest download |

`cap_memory.py` gained in 5.1 what we talked about (episodic memory over
`store.py`'s `turns_fts`), yearly birthdays, and writing to or calling a
relative through the memory. `nudges.py` holds the moments in which ZETA may
speak first (Settings › AI › ZETA speaks first, off by default:
`ui/moments_settings.py`); it has no action of its own and runs only through
`/usr/libexec/zeta-nudge`.

Voice: `conversation.py` (`Super + J`, `zeta --talk`), `wake.py` ("Hey ZETA",
off by default), `kitten.py` and `kokoro.py` (the natural voices). The ZETA
window: `core/particles.py` (her face: 4096 particles, forms in
`/usr/share/zeta/avatar/forms.npz`), `core/face_view.py` (draws it over the
whole view), `core/presence.py` (the glass pyramid, used only when numpy or
the forms are missing), `core/screen.py`, `core/zeta_mode.py`,
`core/opened.py`; first start and good morning:
`core/firstrun.py`, `core/welcome_ui.py`, `core/greeting.py`.

Helpers in `/usr/libexec` (each one does one thing and exits, unless said):

| Helper | Started by | What it does |
|---|---|---|
| `zeta-remind` | the transient user timer of each reminder | rings a reminder, timer or alarm |
| `zeta-calendar-feed` | by hand | writes the reminders as a calendar feed |
| `zeta-dictate`, `zeta-read-aloud` | `Super + D`, `Super + R` | dictation, reading the selection aloud |
| `zeta-captions` | `Super + C`, Settings | the live captions bar (runs while captions are on) |
| `zeta-greeting` | `zeta-session`, the lock screen wrapper | first start and good morning |
| `zeta-wake` | `zeta-wake.service`, only when turned on | listens for "Hey ZETA" |
| `zeta-resume` | `system/power.py`, hypridle before sleep, a 10-minute transient timer | notes the open apps |
| `zeta-repair-notice` | `zeta-health` | tells the user once that a service stopped |
| `zeta-restore-point` | the APT hook `80zeta-restore-point`, Settings | restore points (root) |
| `zeta-snapshot-restore` | Settings › Backup, pkexec (password every time) | goes back to a restore point through `zeta-snapshot restore`, then restarts (6.0) |
| `zeta-update-check` | `zeta-update-check.service` (started by the APT hook `81zeta-update-check`), `zeta-update-notice.service` (user) | the quick check after each package change (`system/update_check.py`, same as `zeta-selftest core`) and the notification "Something broke after the update" (6.0) |
| `zeta-battery-limit` | Settings, pkexec, `zeta-battery-limit.service` | battery charge limit |
| `zeta-fingerprint` | Settings, pkexec | fingerprint for sudo and password windows |
| `zeta-family` | Settings, pkexec, transient root timers | parental controls |
| `zeta-screentime-mark` | hypridle, the lock screen wrapper | one line of screen time |
| `zeta-phone-firewall` | Settings › Phone, pkexec | opens or closes the phone link ports (LAN only) |
| `zeta-wine` | a double click on a `.exe` or `.msi` | Windows programs |
| `zeta-semantic` | `zeta-semantic.timer`, only when the optional model is there | search by meaning |
| `zeta-rule` | `zeta-rule@.service`, `zeta-event@.service`, `zeta-workspaces` (a window that opens) | runs the rules that match one event (5.1) |
| `zeta-device-event` | the udev rule `80-zeta-events.rules` (root) | writes one fixed word for a power or headphones change to `/run/zeta-events/` and refreshes the battery icon; nothing of the device is passed on (5.1) |
| `zeta-event-wanted` | `ExecCondition` of `zeta-event@.service` | lets the event through only when a rule or a moment listens for it (5.1) |
| `zeta-nudge` | `zeta-nudge@.service`, `zeta-screentime-mark`, a timer 90 s after login | the moments in which ZETA speaks first and the routine proposal; exits at once when the switch is off (5.1) |
| `zeta-alarm-wake` | `zeta-alarm-sync.path`/`.service` (as the user), `zeta-alarm-wake.path`/`.service` (root) | wakes a suspended computer about 25 s before an alarm (5.1) |
| `zeta-brain` | the welcome, Settings › AI (after a click) | downloads ZETA's brain on a lite system, resumable, then installs it through `zeta-brain-install` (`intelligence/brain.py`, 6.0) |
| `zeta-brain-install` | `zeta-brain`, pkexec (no password for the person at the computer) | copies only the pinned model files into Ollama's store, checking every byte, and restarts Ollama (`intelligence/model_store.py`, 6.0) |

New units: `zeta-index-first.service` (first content index at the first
login), `zeta-photos-describe.timer`/`.service` (photos described only while
locked and on AC power, with the optional vision model),
`zeta-semantic.timer`/`.service`, `zeta-wake.service` (never enabled by
default), `zeta-osk-hotplug@.service` (started by udev), and the system unit
`zeta-battery-limit.service`.

Why there are two helper folders: `/usr/libexec` holds the desktop helpers
above; `/usr/local/libexec` holds nine older helpers of the system and the
installer (`zeta-health`, `zeta-recovery`, `zeta-update-reminder`,
`zeta-radio-region`, `zeta-bootloader-config`, `zeta-crypt-target`,
`zeta-apt-sources`, `zeta-ssh-installed`, `zeta-verify-boot`). They stay
there on purpose (checked in 6.0): their path is written where an in-place
upgrade cannot change it safely while the system runs. The system unit
`zeta-health.service` (its timer can fire during the upgrade), the user units
`zeta-update-reminder.service` and `zeta-recovery.service` (open sessions keep
the old path until the next login), the udev rule `60-zeta-radio-region`, the
Calamares link `calamares-bootloader-config` made by hook 0100 (not part of
the upgrade files), four Calamares `shellprocess` configs, `zeta-reinstall`
and the upgrade's own file list. Moving them would need a migration step (old
paths kept as links for one release, every user manager reloaded) that only a
VM upgrade can prove. New helpers go in `/usr/libexec`.

Units of 5.1, all started by events, none resident: the udev rule
`/etc/udev/rules.d/80-zeta-events.rules`; the user units
`zeta-power-event.path`, `zeta-audio-event.path` (enabled for every user in
`/etc/systemd/user/default.target.wants`), `zeta-event@.service`,
`zeta-rule@.service`, `zeta-nudge@.service`, and one timer per time rule in
`~/.config/systemd/user`, written and removed with the rule. Alarm wake-up:
`zeta-alarm-sync.path`/`.service` (user) write the time of the next alarm to
`/var/lib/zeta/wake/<uid>` (`/etc/tmpfiles.d/zeta-alarm-wake.conf`), and the
hardened system units `zeta-alarm-wake.path`/`.service` turn it into one
transient timer with `WakeSystem=yes`; root reads only a number from that
file, never a command or a path.

`system/hypr_ipc.py` (5.1) talks to Hyprland's command socket directly
instead of starting a `hyprctl` process each time; the bar, the window list
and the workspaces use it and fall back to `hyprctl` outside a session. The commands `zeta-photos`, `zeta-osk` and
`zeta-game-mode` are in `/usr/local/bin`.

Settings pages of 5.0 (`usr/lib/zeta/ui/`): `privacy_page.py` (microphone,
camera and screen use, guest mode, what leaves this computer),
`phone_page.py`, `screentime_page.py` with `family_dialog.py`,
`photos_page.py`, `memory_page.py` (Settings › AI › What I know about you),
`today_facts.py` (Settings › AI › Today's facts), `vision_settings.py`,
`voice_settings.py`, `moments_settings.py` (Settings › AI › ZETA speaks first, 5.1), and the groups `restore_points_group.py` (Backup),
`battery_limit_row.py` and `game_mode_group.py` (Power & Battery),
`fingerprint_group.py` (Account), `osk_group.py` (Accessibility),
`hotspot_group.py` (Wi-Fi & Network).

## Memory pressure

An 8 GB computer must not freeze when memory runs out. `earlyoom`
(`/etc/default/earlyoom`) acts when less than 12% of the memory and 20% of
the swap are free, and stops the process with the highest score. The score
is the kernel's `oom_score`: the process's share of the memory plus its
`oom_score_adj`; earlyoom then takes 300 off the programs of its `--avoid`
list and adds 300 to those of its `--prefer` list (matched on the process
name, at most 15 characters: a script started by its own name carries it,
`tools/check-process-names.py` checks the lists). The order, first to go
first:

| Who | oom_score_adj | Memory limits (MemoryHigh / MemoryMax) | Why |
|---|---|---|---|
| Content index: `zeta-index`, `zeta-index-first`, `zeta-index-watch` | 800 | 20% / 35% | started again later, loses nothing |
| Search by meaning: `zeta-semantic` | 800 | - / 512M | runs only while the screen is locked |
| Photo descriptions: `zeta-photos-describe` | 800 | 512M / 1G | one photo decoded at full size: about 150 MB for 48 megapixels, twice while it is turned upright, plus about 80 MB of Python and GTK |
| ZETA CORE engine `zeta-ai-engine`, Colibri `zeta-colibri` | 500 | 55% / 65%, 70% / 80% | another engine answers meanwhile; ZETA starts it again at the next question |
| Other user services (`zeta-wake`: 300M / 400M, rules, reminders) | 100 | | the user's service manager runs at 100 |
| The session: Hyprland, bar, notifications, panels, ZETA, desktop icons | 0, and earlyoom's `--avoid` | | what the user is looking at |

Preferred by earlyoom: Ollama and its runner (`ollama`, `llama-server`),
OCR and PDF text extraction, Firefox's tab processes, and the short-lived
helper of ZETA's answer in the search panel (`zeta-search-ans`). A user service cannot
ask for less than 100: user@.service gives the user's service manager 100
and the kernel lets only privileged processes go lower (systemd would
ignore it), so the session's programs, started by Hyprland outside the
service manager, keep 0. `tools/tests/test_memory_limits.py` checks the
order and the limits. Ollama's own limits follow the memory tier
(docs/AI.md, "The Ollama service").

## Languages

The image starts in English (`en_US.UTF-8`, US keyboard). The UI text in the
code is English; `po/it.po` holds the Italian translation, compiled at build
time into `/usr/share/locale/it/LC_MESSAGES/zetarays.mo` (the build stops if a
string has no translation). The installer (Calamares) writes the chosen
language, keyboard and time zone into the installed system. Settings >
Language & Region (`ui/language_page.py`, with the privileged helper
`/usr/libexec/zeta-language`) changes language, regional formats, keyboard
layout and the Fcitx 5 input method; the supported languages are listed in
`/usr/share/zeta/languages.json`. With a language other than English or Italian,
the ZETA RAYS apps stay in English.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| `Super` or `Super + Space` | App launcher |
| `Super + S` | Search (apps, actions, files, content) |
| `Super + W` | Open and minimized windows |
| `Super + H` | Minimize the active window |
| `Super + M` | Maximize / restore the active window |
| `Super + Shift + Left` / `Right` | Snap the active window to the left / right half (a tiled window moves in the layout) |
| `Super + Shift + Up` / `Down` | Maximize / restore the active window (back to its place before the snap) |
| `Super + Z` | Snap layouts: halves, thirds, quarters, centered; click a zone |
| `Space` (Files, Desktop) | Quick Look of the selected file: Space or Esc closes, Enter opens |
| `Super + Q` | Close the active window |
| `Super + F` | Full screen |
| `Super + V` | Clipboard history: click or Enter pastes, Delete removes an entry |
| `Super + .` or `Super + Ctrl + Space` | Emoji (a click inserts the emoji) |
| `Super + Shift + V` | Floating / tiled window |
| `Super + Enter` | Terminal |
| `Super + E` | File manager |
| `Super + B` | Browser |
| `Super + I` | Settings |
| `Super + T` | Light / dark theme |
| `Super + J` | Talk with ZETA: a voice conversation starts; again while she speaks: she stops and listens; again otherwise: the conversation ends |
| `Super + Shift + J` | ZETA mode: ZETA full screen, with what she opened and what she did (Undo); again or Esc: back to the window |
| `Super + Shift + T` | Text from an area of the screen (OCR), copied to the clipboard |
| `Super + D` | Dictation: what you say is typed into the window in front; again, or 2 s of silence: it ends |
| `Super + R` | Read the selected text aloud; again or Esc: she stops |
| `Super + C` | Live captions of what the computer plays, in a bar at the bottom of the screen; again: off |
| `Super + Shift + S` | Screenshot of an area, saved to Pictures/Screenshots and copied to the clipboard |
| `Print` | Screenshot toolbar: area, window, full screen, screen recording, timer, options |
| `Shift + Print` / `Alt + Print` | Screenshot of the full screen / of the active window |
| `Super + Shift + R` | Start a screen recording (click a screen or drag an area); press again to stop |
| `Ctrl + Tab` | App switcher (`Ctrl + Q` inside it closes the chosen app) |
| `Super + Shift + W` | Every window back inside the screen, title bar and buttons within reach; full screen windows leave full screen (also a button in the Windows list) |
| `Super + drag` / `Super + right-drag` | Move / resize a window, grabbing it anywhere (also one larger than the screen); dragged against the left or right edge it fills half, near a corner a quarter, against the top the screen (Settings › Windows & Multitasking) |
| `Ctrl + Alt + Esc` | Force quit: crosshair, click the frozen window (background = full list, including programs without a window) |
| `Ctrl + Shift + Esc` | Emergency: closes the active window at once, without any interface |
| `Ctrl + Alt + Delete` | Emergency panel |
| `Super + A` | Control Center |
| `Super + L` | Lock the screen |
| `Super + Esc` or `Super + Shift + E` | Power menu |
| `Super + 1…3` | Switch workspace (`Super + Shift + 1…3` moves the window) |
| `Super + plus` / `Super + minus` | Zoom in / out around the pointer (`Super + 0` back to normal size) |
| `Super + Alt + S` | Screen reader (Orca) on or off |

Desktop icons are used with the mouse: double-click to open, right-click to
rename, move to the Trash, create folders and documents, and change the icon
of a shortcut ("Change Icon…", also from Properties). The chosen image is
copied to `~/.local/share/zeta/icons`, so it stays in place even if the
original is moved or deleted. The desktop deliberately does not take keyboard
focus: a full-screen surface holding the focus would stop you from typing in
any other window. The one exception: right after a click on an icon, while
the pointer stays on the Desktop, Space opens Quick Look and Esc clears the
selection; moving the pointer onto a window or activating one gives the
keys back at once.

## Hiding the base system

Debranding happens in three places:

1. **Build hook** (`0100-zeta-branding`): rewrites `os-release`, `issue`,
   `motd`, the system logo, and the boot and login themes.
2. **Boot menu** (`bootloaders/`): ZETA RAYS logo and English entries.
3. **`.disk/info`** (`9000-zeta-disk`): the boot media identifies itself as
   ZETA RAYS OS.

See [BRANDING.md](BRANDING.md) for the full list of rewritten places.
