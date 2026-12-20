<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# ZETA RAYS OS 6.0 "Obsidian": release notes

ZETA RAYS OS 6.0 "Obsidian": a much stronger ZETA, who can now use the apps
on the screen for you, a system that is harder to break, and a desktop you
can shape. New images, now also in a lite version, and for computers with
5.0 or 5.1 an update through Settings › Software Update (the system then
shows version 6.0). Everything still runs on your computer, and nothing new
stays running in the background.

## ZETA
- **ZETA uses the computer**: ask "use the computer to turn on the night
  light", "fill in this form", "book me a table" or, after a question, "do it
  for me", and ZETA works in the apps on the screen, step by step, while you
  watch. A task of several steps shows its plan first and asks once. At each
  step she looks at the window in front, does one action and checks that
  something changed. Three modes, in Settings › AI › ZETA uses the computer:
  Guide (she shows where to click, and you click), Background (the default:
  she presses buttons and fills in fields through the apps' accessibility,
  and your pointer stays yours) and Drive (she also moves the pointer,
  drags and types; off until you choose it, and explained the first time). Press Esc
  twice or say "stop" to stop her; moving the mouse or typing pauses her, and
  "continue" goes on. She stops by herself after 40 steps or 10 minutes.
  - **What she never touches**: password fields, password and administrator
    prompts, the lock screen, the terminal unless you ask for it, and the
    Settings pages for accounts, users, security, firewall, privacy, screen
    time, recovery and AI. She never types what looks like a password or a
    card number, and never touches the apps you list in Settings. Sending,
    buying, paying, deleting, publishing, installing and closing unsaved work
    always ask first; "Don't ask again for this app" lasts only until the task
    ends and is never offered for a payment. "Ask before every action" makes
    her ask at every step.
  - **The screen never leaves the computer**: pictures of the window go only
    to the model on your computer. Every step is written in the actions log
    and Settings shows the recent sessions (steps, results and apps), never
    what she typed.
  - **Which model**: without a model that sees, she works with the buttons
    and fields the apps describe through accessibility. To also see the
    screen, on 8 and 16 GB Settings offers to download a model that sees (on
    8 GB the same 3.3 GB model as "Let ZETA see", with one model in memory at
    a time); on 32 and 64 GB the chat model already sees.
  - **From Search**: when what you type looks like a task, the last row is
    "Do it for me", which opens ZETA with the plan.
  - **What she learns**: when a task goes well, ZETA keeps its steps as a
    learned routine, and a similar request later ("search dogs in Firefox"
    after "search black cats in Firefox") repeats them, checking each one,
    without planning again. A routine never keeps what she typed, only the
    words of your request. Notes about an app ("Firefox: the menu is top
    right") are read only when that app is in front. Both are in Settings ›
    AI › ZETA uses the computer, where you rename or delete them.
  - **Quick and careful**: scrolling, tabs, zoom, going back, a key
    combination or opening an app happen at once, with no model. After
    "Don't ask again for this app" she still counts down before sending or
    deleting there, with Cancel and Now: "Seconds to cancel an action already
    allowed" sets it, from 0 to 30 (5 by default).
  - **Other apps can use ZETA's hands**, only if you turn it on: "Let other
    apps on this computer use ZETA's hands" opens them to apps on this
    computer through the open MCP standard, with a token, the same rules and
    the same Esc twice. Off by default.
  - The design follows the ideas of freefall, an open source project (MIT
    license); no code of it is copied.
- **Exact answers by code**: sums, percentages, VAT, units, dates, time
  zones, number words and roman numerals, loans and interest, algebra
  (equations and systems, derivatives, integrals, limits, sums) and school
  physics with the CODATA constants. The number is always computed on the
  computer; when something can't be worked out exactly she says so. Exchange
  rates come from the European Central Bank, with their date.
- **Knowledge with sources**: facts about people, places, films and works
  from Wikidata, meanings and synonyms from Wiktionary, books from Open
  Library, articles from Wikipedia; public holidays and sunrise and sunset
  are worked out on the computer. Each answer names its source, and a fact
  no source confirms carries "Not verified online". Settings › Privacy lists
  each of these services.
- **The offline encyclopedia** (optional): Settings › AI › Offline
  Encyclopedia downloads Wikipedia in Italian or English, with the
  introductions and key facts (3.5 or 14.4 GB) or the full articles without
  pictures (10.7 or 52.7 GB), with Pause and Resume. ZETA then answers
  questions of history, geography, science and art with no internet.
- **The graphics card (experimental)**: Settings › AI › Graphics card lets
  ZETA answer on an AMD, Intel or NVIDIA card (Vulkan). If the card turns out
  slower than the processor, or the engine stops on it, ZETA goes back to the
  processor by herself, tells you once, and Settings offers "Try again". The
  NVIDIA driver installs and uninstalls from the same page, with a progress
  bar.
- **The right model for each computer**: after her first five real answers
  ZETA knows how fast she writes on your computer. Under 6 words per second
  she moves once to the next lighter model, and Settings › AI says why, with
  the speed measured there. With the graphics card on, its memory can make
  room for a larger model. Settings › AI names the level of this computer:
  Base (up to 12 GB of RAM or an Intel N-series processor), Medium (from
  12 GB), High (from 28 GB) or Top (from 56 GB). The High and Top models are
  downloaded only on your click.
- **Questions written the way people write**: typos, missing accents or
  apostrophes, words in another order, all capitals, or a question said
  aloud with the numbers in words ("twenty percent of three hundred and
  fifty") get the same answer as the clean question. A corrected word only
  chooses where to look: it never starts an action.
- **More exact answers**: greatest common divisor and least common multiple,
  prime numbers with their factors ("91 = 7 × 13"), leap years, "2/3 of 90"
  and exact fractions ("1/3 + 1/4 = 7/12"). Chemistry facts (symbol, atomic
  number, formula, boiling and melting point) come from Wikidata, with the
  source.
- **She looks where you point**: Super + Shift + Space, then drag over a part
  of the screen. ZETA reads the text there and explains it, translates it
  into your language or copies it, and Stop ends her answer. "Look here"
  works by voice too. The text window (Super + Shift + T) gains Ask ZETA and
  Translate.
- **Answers in Search**: ask a question in Search (Super + S) and ZETA's
  answer appears in the first row as she writes it. Enter carries it into
  her window, where the conversation goes on. Search only answers: anything
  that acts on the computer opens in ZETA's window, with its confirmations.
- **"What did I miss today?"**: unread mail, today's reminders and events,
  the notifications since you unlocked, the downloads finished today, the
  updates waiting and what ZETA did, in a card she reads in under 30 seconds.
- **Music on streaming services**: "play Bohemian Rhapsody on Spotify",
  "put on some jazz on Deezer", "play Daft Punk on Apple Music". ZETA opens
  the service on what you asked (the Spotify app when it is installed,
  otherwise the service's site in Firefox) and presses Play on the first
  result: YouTube Music, Spotify, Apple Music, Amazon Music, Deezer and TIDAL.
  She never signs in and never answers cookie banners, payment pages or
  password fields: when a service asks you to sign in or to choose about
  cookies, she tells you, and you do it. Esc stops her before she presses.
  Then "pause", "next song" and "what am I listening to?" work on it, and
  "pause" silences every player that is playing, ZETA's own included.
  "Search for Queen on Deezer" only opens the results. Without a service
  named, your Music folder comes first; when nothing in it fits, the service
  you named last, if you named one and looking online is on.
- **Tidy by topic**: "organize my documents by topic" puts documents into
  folders named after what they talk about, and photos into folders such as
  "2019-07 Paris" (the place is worked out on the computer). A plan first, as
  always, and Undo.
- **A name for a file**: "suggest a name for this file" reads it and
  proposes a name; "rename it" uses it, and Undo brings the old one back.
- **"Explain this error"** with nothing selected looks at the last command
  that failed in the terminal, and at what it printed.
- **Plans**: a plan that changes something shows its card and asks once for
  the whole plan; a plan that only reads starts at once.
- **Stop stops everything**: translations, explanations of an area and mail
  drafts end as soon as you press Stop.
- **"Always reply in the system language"** now follows the language of the
  system even when ZETA's windows are not translated into it (a Czech system
  gets answers in Czech), and "translate it" knows all 35 languages of the
  system.
- Numbers are written the way your language writes them: in Italian the
  speed of a model reads "3,8", not "3.8".

## Install, repair and update
- **Lite images**: `zetarays-6.0-amd64-lite.iso` and
  `zetarays-6.0-arm64-lite.iso` leave out ZETA's chat model, so they are much
  smaller. At the first start ZETA offers to download the model that suits
  the computer (2.2 to 2.5 GB); Settings › AI › ZETA's Brain shows the
  progress, with Pause and Resume. Voices, search by meaning and commands
  work without it. On a 4 GB computer, where no model fits in memory, ZETA
  says that her AI needs 8 GB instead of offering the download.
- **Check This Computer**: from the USB stick, before installing, one window
  says whether the computer is ready, with which limits and why: processor
  and memory, disks, graphics card, start-up (BIOS or UEFI, Secure Boot),
  Wi-Fi and sound, and how fast ZETA would answer there.
- **The installer** asks for 15 GB of free disk and warns, without stopping,
  when the computer has less than about 7 GB of memory (3.5 GB with a lite
  ISO, which suits computers with 4 GB).
- **Reinstall keeping your files**: the boot menu of the USB stick has
  "Repair an installed ZETA RAYS". It replaces the system and keeps your
  files, accounts and passwords, Wi-Fi networks, the services you turned on
  and your protected folders; it can also go back to a restore point or
  repair only the boot loader. It shows its plan and a simulation first, and
  asks you to type the name of the computer. On an installed system,
  Settings › System › Recovery downloads the image, checks it and restarts
  into the same tool.
- **Restore points in one click**: Settings › Backup › Restore… brings the
  system back to a restore point and restarts. It asks for the password every
  time.
- **A check after every update**: the system makes sure it can still start
  (kernel files, boot menu, the desktop's programs, the ZETA RAYS apps, the
  core services). If something broke, a notification offers "Go back to
  before the update".
- **Disk encryption**: an encrypted installation asks for the password once,
  with your keyboard layout. In the Security app (also from Settings ›
  Security), Disk encryption makes a recovery key you can print or save,
  and can open the disk with the computer's TPM security chip.
- **Safer when memory runs out**: the background jobs (search index, photo
  descriptions) give way first; the bar, the panels and ZETA's window are
  protected.

## Desktop
- **Five Obsidian wallpapers**: black, blue, purple, green and red, in 4K.
  Obsidian black is the new default, on the desktop and the login screen.
  At the end of the gallery in Settings › Appearance › Wallpaper, the Solid
  color tile opens the color picker, for any color.
- **Any color as the wallpaper**: Settings › Appearance › Colors has 24
  colors, your own color (picker or HEX code), recent colors, two-color
  gradients (linear at any angle, or radial) and a color that follows the
  accent. By voice: "set the wallpaper sage green", "a blue and purple
  gradient". A solid color is drawn without an image, so it uses almost no
  memory.
- **Transparency level**: a slider in Settings › Appearance › Effects, from
  solid to twice the usual; Settings › Accessibility › Reduce transparency.
- **Snap while dragging**: drag a window by its title bar (or anywhere while
  holding Super) against an edge: left or right for half the screen, a
  corner for a quarter, the top to maximize. A preview shows where it goes.
  The switch is in Settings › Windows & Multitasking.
- **Right-click menus**: Settings › Desktop & Icons › Right-click Menus
  chooses which ZETA items appear (Quick Look, Copy Text from Image, Ask ZETA
  to Summarize, Share with ZETA Share, administrator actions, Folder Color).
  The desktop menu gains Summarize and Share, and New lists document
  templates (text and Markdown; office documents once an office app is
  installed).
- **A key for ZETA**: the Copilot key of new laptops talks with ZETA, and so
  do the Assistant keys. Settings › Keyboard & Mouse › ZETA's shortcuts
  changes ZETA's eight keys, and checks that the new keys are free.
- **Time limits per app**: parental controls can give each app a daily
  limit, from 15 minutes to 4 hours, with a warning before the end. While a
  family web filter is on, Firefox's secure DNS stays off, so the filter
  cannot be bypassed.

## Fixed from 5.1
- The Quick Look action and its Space shortcut never reached the file
  manager of homes made with older releases: the step stopped with an error
  at every login.
- Tidying photos by month put some photos in the wrong month (a camera date
  left blank or zeroed, a date only in the digitized field, an impossible
  date): the tidy now uses the same date as Photos.
- "Open my latest download" could open a download that was still in
  progress.
- "Plan for this computer" in Settings › AI could give the reason of another
  model.
- Repairing the boot loader used a wrong disk name on BIOS computers, and a
  partition instead of the disk on encrypted or LVM systems.
- Installing on a BIOS computer (no UEFI) stopped at the boot loader step:
  the installer asked for a package the USB stick does not carry.
- A folder in /etc/zeta/protected-paths followed by a comment on the same
  line was still copied into restore points.
- The Security center showed disk encryption as active when only an external
  drive was unlocked.
- "Always reply in the system language" answered in English when ZETA's
  windows were not translated into the system language.
- Stop did not stop a translation or another text action.
- The part of the screen read for text was saved in /tmp: it now stays in
  your private folder and is deleted when the card closes.

## Behavior changes in 6.0

- ZETA WATCH no longer reports "New open port" for the short-lived UDP
  sockets a browser opens while a page streams audio or video; a browser
  listening on TCP, or on a UDP port under 1024, is still reported.
- "Play some relaxing music" with no matching song in the Music folder (or
  no Music folder) now opens the streaming service you named last, while
  looking online is on; without one it says how to name a service (5.1
  only said that nothing matched). "Play the music in my folder" still uses
  only the Music folder.
- "Pause" now pauses every player that is playing (5.1 paused one of them),
  and it reaches ZETA's own music player also while a browser tab with
  sound is open.
- With "Transparency and blur" off, the bar, the panels and the
  notifications are solid too (5.1 kept them see-through).
- A plan that changes something always asks once before it starts (5.1
  asked only when one of its steps needed a confirmation).
- The six solid-color wallpaper images are gone: a desktop that used one
  gets exactly the same color, drawn without an image.
- Circuit core, Goddess, Rays, Red waves and Terminal are gone (18 wallpapers
  remain). A desktop that used one of them, or that still had the default
  wallpaper of an earlier release (the Blue or Black pyramid), gets Obsidian
  black once; choosing a pyramid again afterwards sticks.
- "Erase disk" and "Replace a partition" in the installer now make a
  separate 1 GB /boot partition, with or without encryption.
- Going back to a restore point asks for the administrator password every
  time, even right after making one.
- While a family web filter is on, Firefox's secure DNS is off for every
  account of the computer.
- switcheroo-control is no longer installed (nothing in ZETA RAYS used it);
  the update removes it when no other program needs it.

## Updated components
- Every Debian package at its latest trixie version with the security
  updates of the build day (as at every release).
- Ollama 0.40.21 → 0.40.24 (security fix in its Go runtime, sturdier
  model downloads, newer llama.cpp; ZETA CORE retested with it).
- LocalSend 1.19.0 → 1.19.1 (two security fixes: the fingerprint of a
  favorite device is checked, oversized requests are refused).
- Speech recognition libraries: certifi, urllib3 and websockets with
  their security fixes.

## Known limits of 6.0
- Music on streaming services: when the Spotify app does not describe its
  buttons through accessibility, ZETA opens the results there and you press
  Play. Spotify, Apple Music, Amazon Music, Deezer and TIDAL need an
  account (some a subscription) to play in full; YouTube Music plays without
  one (with its ads), and without an account Apple Music plays only a short
  preview, which ZETA says. If a site renames its Play button, ZETA opens the results and asks you
  to press Play. Sites with protected music need Firefox's "Play
  DRM-controlled content" setting. There is no Spotify app for arm64: there
  ZETA uses Spotify's web player.
- Updating 5.0 or 5.1 to 6.0 through Settings › Software Update keeps the
  AI engine at its version (0.40.21) and makes no restore point first; the
  upgrade file does both.
- ZETA uses the computer: she drags only in Drive (in Background a menu or
  the keyboard often does the same). She does not always reach the end of a
  task: then she stops and says what is missing. How fast a session runs on
  a computer without a graphics card has not been measured yet. In apps that do not describe their buttons
  and fields through accessibility she needs a model that sees the screen,
  and Drive to click there.
- The graphics card is experimental and uses Vulkan only (no CUDA, no ROCm).
  On arm64 and in virtual machines ZETA uses the processor. The NVIDIA driver
  cannot be installed while Secure Boot is on: the page explains why.
- With a lite image ZETA needs the internet once, at the first start, to
  chat; until then she does commands, search and voice, but no
  conversation.
- Reinstalling from the internet is not offered on encrypted disks (the USB
  stick works there). Programs installed with apt are listed after a
  reinstall, not installed again.
- Opening the disk with the TPM chip needs the internet when you turn it on:
  its programs are installed at that moment.
- App time limits count the time an app is in front in the child's session:
  they are less strict than the daily limit, as the dialog says.
- The Copilot key works only when the kernel sends it: on some laptops with
  an older keyboard controller it does nothing.
- A window snapped to an edge keeps its new size when you drag it away.

## Getting it

- New images: `zetarays-6.0-amd64.iso` / `.ova` (Intel and AMD) and
  `zetarays-6.0-arm64.iso` / `.ova` (Apple Silicon and ARM), and the lite
  ISOs `zetarays-6.0-amd64-lite.iso` and `zetarays-6.0-arm64-lite.iso`
  (without ZETA's chat model, downloaded at the first start), from
  https://zetarays.org/ (Download).
- Already on 5.0 or 5.1: Settings › Software Update installs 6.0 (or, in a
  terminal, `sudo pkcon refresh && sudo pkcon update`).
- On 4.5: the upgrade file `zetarays-6.0-upgrade-ARCH.run`, as described in
  the README (it also upgrades 5.0 and 5.1).
