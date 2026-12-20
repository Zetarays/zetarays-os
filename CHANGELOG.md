# Changelog

## 6.0 "Obsidian" - 2026-12-18

ZETA RAYS OS 6.0 "Obsidian": a much stronger ZETA, who can now use the apps
on the screen for you, a system that is harder to break, and a desktop you
can shape. New images, now also in a lite version, and for computers with
5.0 or 5.1 an update through Settings › Software Update (the system then
shows version 6.0). Everything still runs on your computer, and nothing new
stays running in the background.

### ZETA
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
  you used last.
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

### Install, repair and update
- **Lite images**: `zetarays-6.0-amd64-lite.iso` and
  `zetarays-6.0-arm64-lite.iso` leave out ZETA's chat model, so they are much
  smaller. At the first start ZETA offers to download the model that suits
  the computer (2.2 to 2.5 GB); Settings › AI › ZETA's Brain shows the
  progress, with Pause and Resume. Voices, search by meaning and commands
  work without it.
- **Check This Computer**: from the USB stick, before installing, one window
  says whether the computer is ready, with which limits and why: processor
  and memory, disks, graphics card, start-up (BIOS or UEFI, Secure Boot),
  Wi-Fi and sound, and how fast ZETA would answer there.
- **The installer** asks for 15 GB of free disk and warns, without stopping,
  when the computer has less than about 7 GB of memory.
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

### Desktop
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

### Fixed from 5.1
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

### Behavior changes in 6.0
- "Play some relaxing music" with no matching song in the Music folder (or
  no Music folder) now opens the streaming service used last, or the
  Spotify app, or YouTube Music; 5.1 only said that nothing matched. "Play
  the music in my folder" still uses only the Music folder.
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

### Updated components
- Every Debian package at its latest trixie version with the security
  updates of the build day (as at every release).
- Ollama 0.40.21 → 0.40.24 (security fix in its Go runtime, sturdier
  model downloads, newer llama.cpp; ZETA CORE retested with it).
- LocalSend 1.19.0 → 1.19.1 (two security fixes: the fingerprint of a
  favorite device is checked, oversized requests are refused).
- Speech recognition libraries: certifi, urllib3 and websockets with
  their security fixes.

### Known limits of 6.0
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

## 5.1 - 2026-12-14

ZETA RAYS OS 5.1: new images, and for computers with 5.0 an update through
Settings › Software Update (the system then shows version 5.1). Everything
runs on your computer, and nothing new stays running in the background.
The manual, in Italian and English, is a PDF on the download page.

### New things to ask ZETA
- **Exact answers**: "how much is 15 times 23?", "convert 10 miles to km",
  "how many days until Christmas?", computed exactly, without the model.
- **Music**: "what song is this?", "play some relaxing music" (from your
  Music folder), "turn down just the music", "pause", "resume".
- **Shut down later**: "shut down the computer in 30 minutes" (always
  confirmed, with a warning one minute before), "cancel the shutdown".
- **Airplane mode** by voice; Undo turns back on only the radios that were on.
- **Archives**: "zip the photos folder", "extract photos.zip" (into a new
  folder, nothing overwritten), "what's in photos.zip?".
- **Her voice**: "speak more slowly", "speak louder", "use a male voice".
- **"Where did I put the insurance letter?"**: files by name and by content
  in one list.
- **Windows and screen**: "put Firefox on the left and the terminal on the
  right", "start a screen recording", "open my latest download".
- **Small things**: "press the Tab key", "set a pasta timer for 9 minutes",
  "is there an update?", "make it brighter", "which version do I have?",
  "change the wallpaper".
- **"Hey ZETA, what time is it"** in one breath: she answers without asking
  again.
- **Alarms wake the computer** from suspend, about 25 seconds before they
  ring.

### Rules, moments and routines
- **Rules said by voice**: "when I connect the headphones, set the volume to
  30%", "turn on do not disturb when I open Firefox", "every evening at 11 pm
  turn on do not disturb". "What rules do you have?", "remove the headphones
  rule", and Undo. Rules never run anything that needs a confirmation.
- **ZETA can speak first** (off by default, Settings › AI › ZETA speaks
  first): a finished download, low battery, a break after two hours, a
  birthday tomorrow. Never during Do Not Disturb, in full screen, in guest
  mode or at night; at most three a day.
- **Routines**: when you open the same apps every morning, ZETA offers once
  a week to make them one word (a scene). "Stop suggesting routines" turns
  it off and forgets what she noted.

### Memory
- ZETA also learns your diet, what you like, your team, the languages you
  speak and whether you prefer short or detailed answers.
- **"What did we talk about yesterday?"**, "did we talk about the
  mortgage?": answers from your saved conversation.
- **Corrections**: "no, I meant the Work folder" does the right thing, and
  next time the same words do it at once. "Forget this correction", or
  delete it in Settings › AI › What I know about you.
- **Family**: "write to my wife that I'll be late" (a draft, never sent),
  "call my daughter" (opens the dialer on your paired phone, you press
  Call), and birthdays you mention become yearly reminders if you say yes.
- When the memory is full (500 facts), the fact ZETA learned by herself and
  used least makes room; what you asked her to remember is never dropped.
- In guest mode or with the memory turned off, ZETA learns and recalls none
  of this.

### Better understanding
- Dates written as numbers ("on 3/2 at 9"), "in a month", "at the end of
  the month", "every year on May 5".
- After the weather, "and tomorrow?" or "what about Saturday?".
- A request with several steps is never done halfway: if one step is not
  understood, ZETA does nothing and tells you which one.
- "Undo only the second" in English, a bare "reply" after reading an email,
  and reminders that start with the time now work.
- Two voices no longer talk at the same time.

### Desktop
- **Six solid-color wallpapers**: black and the five accent colors, in
  exactly the same shades (Settings › Appearance, or "set the blue
  wallpaper"). A bare color now means the solid one; "blue pyramid", "blue
  waves" and "blue logo" find the others as before.
- **Title bars are opaque**, so a video or ZETA's face behind a window no
  longer makes them shimmer.
- A window a pixel or two too large is no longer resized again and again.
- The battery icon changes at once when you plug in or unplug the charger,
  and the bar checks the rest less often: fewer wake-ups and less work.
- ZETA's face draws faster, and the bar talks to Hyprland directly instead of
  starting a program each time.
- **Lighter at rest**: the five bar panels share one process and the text
  editor's light/dark helper runs inside another one, about 90 MB less memory
  on an idle desktop. The menus still open at once. ZETA's window opens
  before her face is drawn, and the bar, the window guard and the search
  index do less work while nothing changes.

## 5.0 - 2026-12-11

Upgrade from 4.5 without reinstalling: `zetarays-5.0-upgrade-{amd64,arm64}.run`.
Full notes: `docs/RELEASE-5.0.md`.

### ZETA, someone you talk to
- **Voice conversation** (`Super + J`): ZETA answers aloud and listens again;
  optional "Hey ZETA" (off by default). New voices Giulia, Chiara, Marco and
  Luca (Kitten TTS 2 Mini) next to Sara.
- **ZETA's face**: thousands of particles that rest scattered, gather into
  the ZETA RAYS symbol and take the form of what she does (a shield, a
  folder, a terminal...). While she speaks they become an oscilloscope that
  follows her voice, across the whole screen in ZETA mode. They react to
  what you write and ask: a folder while you type "create a folder", the sky
  for the weather, Saturn for a question about Saturn. Always alive while in
  view, never cut at the sides. Happy or sad, it shows in the colors and in her voice
  (a little brighter and quicker, or lower, slower and softer). The
  particles take the accent color you choose (White makes them silver), at
  once, also while ZETA is open. ZETA mode (`Super + Shift + J`, `F11`) is
  the same window in real full screen: a window that opens comes in front,
  and `F11` gives ZETA the whole screen again.
- **Welcome and good morning**, **character and memory** with a page that
  shows and deletes everything ZETA knows.
- **Today's facts** (weather, chosen news feeds, Wikipedia, a web page you
  name), one switch turns them all off.
- **Reminders, timers, alarms and notes** without the model; answers from
  **your documents**; **search by meaning** (granite-embedding:278m, built
  only on AC power while the screen is locked).
- **Your own text** (correct, shorten, translate; `Super + D` dictation,
  `Super + R` read aloud), **email drafts** (never sent by ZETA), **settings
  by voice**, **what ZETA did and Undo**, **pick up where you left off** and
  scenes, **explain and repair**, **tidy a folder** (plan first, Undo),
  **ZETA sees** (optional 3.3 GB download).

### ZETA at work
- **Plans in one sentence**: "create the folder trip on the desktop and then
  open it", up to six steps, one confirmation for the whole plan when a
  step needs it; "undo" undoes all of it, "undo only the second" one step.
- **Follow-ups**: "close it", "do it again", "Firefox too", "and tomorrow?"
  after the weather.
- **Without the model**: "open Firefox and go to wikipedia.org", "what time
  is it in Tokyo?" (the system's time zones, nothing goes online), "what's my
  name?" (from her memory, never made up), "who created you?" ("My creator
  is Francesco Megna.").
- **ZETA's hands**: "press Send", "write example.org in the address bar and
  then press Enter", "what can I press?". Buttons that send, buy or delete are
  always confirmed; password fields and the lock screen are never touched.
- **Terminal**: "ls -la", "cd Documents", "ping google.com", "scan my
  network", "update the system" (a confirmation, then a terminal for the
  password). Scans stay on this computer and the local network.
- **Mail**: "do I have new email?", "read Marco's email", "reply to it" (a
  draft, never sent by ZETA).
- **Network administrator**: "is my network safe?", "who is connected?",
  "block 203.0.113.5 for an hour"; the local network is never blocked by
  default.
- **Safe by design**: a plan step whose button, target or window changed
  after the confirmation is asked again; ZETA types only into the window it
  found, only while that window is in front, and never while the screen is
  locked; "undo" on a field puts the old text back only if nobody typed there
  since, and no typed text is written to disk. Buttons such as OK, Yes,
  Allow, Replace or Close without saving are confirmed too. Commands that
  would run other programs, scans outside the home network and Wi-Fi
  passwords go to the terminal or are refused; a command that prints without
  end is stopped, and command lines never reach the logs. "Unblock
  everything" is always confirmed. In guest mode the terminal, firewall
  changes, the security log and the lists of the home network's devices,
  ports and connections are closed; only the overall "am I safe?" check
  still answers.

### The system
- Live captions (`Super + C`), phone link (KDE Connect, on demand), Windows
  programs (Wine on demand), restore points before system updates
  (Timeshift), battery charge limit, fingerprint sign-in, game mode.
- Screen time and parental controls, on-screen keyboard, Wi-Fi hotspot with
  QR code.
- Privacy: a sign in the bar while the microphone, the camera or screen
  sharing is in use; guest mode; Settings › Privacy generated from the real
  switches.
- Search (`Super + S`) reads inside files from the first login; the new
  Photos app; GNOME Calendar shows ZETA's reminders (installed on request).

### Changes
- "Remind me to ..." creates a reminder; "Note that ..." saves a note.
- One engine understands simple commands; the 4.x recognizer is gone.
- `steam-devices` is no longer in the image (installed with Steam).
- The Fortress and Watch wallpapers are gone (18 wallpapers); a desktop that
  used one of them gets the black pyramid.
- BBC News is off by default in the news sources.
- The installer's Partitions page has no preselected choice: the user picks
  Erase disk, Alongside, Replace or Manual (Erase was preselected, also next
  to another system).

### Security, memory and fixes (final audit)
- Devices on the hotspot reach the internet only: never this computer's
  services or the home network (NAS, printers, media servers, VPN overlays).
- Restore points never copy shares and network or external mounts
  (/srv, /mnt, /media, NFS, SMB, FUSE), also when restoring an older one.
- The text of notes and reminders never goes into ZETA's action log, which
  is now readable by its owner only; guest mode also closes the calendar and
  the `zeta` memory commands.
- The battery charge limit asks for an administrator's password.
- Memory on 8 GB: the AI engine gets 55 % / 65 %, describing photos and
  preparing documents never run together, search by meaning reads its
  index in small batches (19.8 MB per query instead of up to 125 MB).
- Photos with names that are not UTF-8, recurring online calendar events,
  tidying photos already in place and two reminders ringing at once fixed.
- Found while writing the manual: the voice conversation heard nothing in
  languages that write decimals with a comma (Italian included); the Wi-Fi
  hotspot never started (dnsmasq was missing); the pointer jumped to the
  window that took the focus; Users showed SSH and background sessions as
  "at this computer"; ZETA WATCH reported avahi's random port after every
  restart; the "Wine is needed" title broke after every word. All fixed. On
  audio with long buffers (virtual machines) talking over ZETA falls back to
  taking turns instead of a garbled voice.
- Settings: own icons for Firewall, Default apps and Photos.
- Last checks before the release: "explain and repair" no longer shows the
  model's citation marks ([1], [2]) and names ZETA's own processes in words
  ("ZETA's voice" instead of "zeta-kokoro"); ZETA's replies are signed
  "ZETA"; the Italian texts use «» everywhere; the particles of a resting
  ZETA mode now follow an accent change too. Asked who made her, ZETA
  answers "My creator is Francesco Megna."

### Known limits
- On a Mac with Apple Silicon, VirtualBox can stop on the logo now and then
  during a restart (about 1 time in 8 in our tests; VMware Fusion: 0 in 11).
  Machine › Reset starts it normally.
- The other limits are in docs/RELEASE-5.0.md.

## 4.5 - 2026-12-06

Upgrade from 4.0 without reinstalling: `zetarays-4.5-upgrade-{amd64,arm64}.run`.

### ZETA CORE, the AI engine
- **ZETA CORE runs the local model**: the llama.cpp server Ollama ships,
  started by ZETA for each user on a private socket (no port, no network),
  with Ollama's own settings, so speed and memory are the same. Ollama stays
  for downloads and model management, and answers automatically whenever
  ZETA CORE can't start (`docs/AI.md`, "ZETA CORE").
- **About three times faster after a pause.** The start of the conversation
  (the system prompt, already read) is saved to disk and restored when the
  model loads again: first reply 7-8 s → 2.4-2.5 s on the reference machine.
- **Colibri, experimental**, for large mixture-of-experts models on
  computers with 32 GB of RAM or more or an NVIDIA card: it keeps the most
  used experts in RAM and reads the others from the disk. Chosen in
  Settings › AI › ZETA CORE › Engine; when it can't start, ZETA CORE answers.
- **Plan and check-up**: Settings › AI › ZETA CORE shows the engine in use
  and why, where the model lives, the expected speed (measured on this
  computer when possible), and a Check button that finds problems (model
  file incomplete, memory, service limit, disk, swap, speed) with a fix for
  each. On the command line: `zeta --plan`, `zeta --doctor`, `zeta --engine`.
- **One model in memory**: the engine that stops answering frees its RAM;
  Windows & Memory and Free Memory also show and free the ZETA CORE and
  Colibri models; the engine stops by itself after the keep time, or a
  minute after the last answer when memory is short.

### ZETA understands more, without the model
- Empty the Trash (with confirmation), go to workspace N, play/pause/next/
  previous for the music or video of any open player, night light on/off.
- «Mi apri il browser», and the everyday verbs open, close and volume in
  Spanish, French, Portuguese and German.
- «What is a CPU?» in Spanish, German, French or Portuguese is a question for
  the model, not a reading of the CPU usage; «kill the program using all the
  CPU» lists the programs that use it instead of reading the usage.
- Tests: `tools/tests/test_zeta_core.py`.

### Desktop
- **Black pyramid**, the wallpaper of 4.5: the desktop of anyone who never
  chose one, the login screen, first in the gallery («black pyramid»,
  «wallpaper 4.5» by name). A desktop still on the blue pyramid of 4.0 moves
  to it once after the upgrade; any other choice is kept.
- **Red pyramid wallpaper**: a new 4K export, with no white line at the
  bottom.

### Privacy
- The privacy text says where ZETA CORE runs (a private channel of your
  account, no network port), what it keeps on disk to answer faster (only
  ZETA's own instructions, never your questions or answers) and how Colibri
  is protected (127.0.0.1, a key only your account can read, nothing sent
  to a port that isn't yours).

### Updated components
- Every Debian package at its latest trixie version with the security
  updates of the build day (as at every release).
- Ollama 0.40.19 → 0.40.21 (newer llama.cpp; ZETA CORE retested with it).
- LocalSend 1.18.2 → 1.19.0 (HTTPS badge, keyboard shortcuts to accept a
  transfer, firewall diagnosis per device); the upgrade from 4.0 installs it
  too.

## 4.0 - 2026-12-02

Upgrade from 3.5 without reinstalling: `zetarays-4.0-upgrade-{amd64,arm64}.run`.

### Data protection during the upgrade
- **The upgrade stops before changing anything** when `/etc/fstab` lists the
  same folder twice, or when a data disk is connected but not mounted (files
  would otherwise be written to the system disk under its mount point).
- **Data disks are recorded on their own.** Every data disk mounted from
  `/etc/fstab` is listed before and checked after the upgrade, also without
  `/etc/zeta/protected-paths` (large disks get a light record: names, sizes,
  dates).
- **Media servers are left alone.** The upgrade never writes `/etc/fstab`,
  `/etc/crypttab`, Samba, NFS, `.mount` units, or the data, settings and
  services of Jellyfin, Plex and Emby; their packages are held while apt runs,
  and the end of the upgrade says whether the server is still running.
- Tests: `tools/tests/test_upgrade_guard.py`.

### Security
- **SSH.** A new installation turns SSH on for the local network only.
  Settings › Firewall & SSH opens it to the internet too; from the internet a
  password login then needs at least 8 characters (or a key), short passwords
  keep working on the local network (`/etc/pam.d/zeta-ssh-internet`).
- **Files as administrator.** A confirmation window lists what will happen
  before the password. New right-click actions: Delete as Administrator
  (into an administrator trash, restorable for 7 days), New Folder as
  Administrator, Permissions as Administrator, Restore Items Deleted as
  Administrator. The root helper removes setuid/setgid and write-for-everyone
  from copied files, never follows links, and refuses system folders,
  mounted disks, home folders and protected paths. Every operation is logged
  (`journalctl -t zeta-admin`). One polkit action per operation.
- **New home folders are private** (0700); existing ones are not changed.
- **Monitor:** the location of IP addresses (which sends them to ipwho.is) is
  now a choice, off by default.
- **ZETA AI service sandboxed** (systemd: read-only system, no access to home
  folders, no new privileges). The Ollama runtime is pinned to a version and
  checked against its published SHA-256 at build.
- **firejail and aide** are no longer preinstalled (they were never set up);
  the Security app installs them with one click.
- **ZETA WATCH alerts after a restart.** Each start of the service gave the
  alert log back to root only, so after the first restart the desktop
  notifier could no longer read it and alerts stopped appearing (they were
  still recorded). The service now keeps the log readable by administrators.
  Alerts that arrive while nobody is logged in are shown at the next login,
  the latest ten plus a note with how many more.

### Desktop
- **Blue pyramid after the upgrade.** A desktop still on Circuit core (the
  3.5 wallpaper, often saved as if chosen) moves once to the 4.0 wallpaper;
  any other wallpaper the user chose is kept (`zeta-wallpaper`).
- **No false graphics errors.** The health check no longer reports "The
  graphics card had an error" for a monitor or TV that sleeps or switches off
  (display link timeouts) or for video transcoding by a media server (Plex,
  Jellyfin) on the video engines; these go to the journal only. A real hang
  of the GPU that draws the desktop is still notified. Common on integrated
  Intel graphics (N100).
- **Overlapping windows**: a click on the window in front always goes to
  that window. The title bar of the active window, even when another window
  covered it, took the click and brought itself back to the front (fix from
  the hyprbars project, applied to the 4.0 build). The keyboard now stays in
  the window you clicked, as on macOS and Windows: passing the pointer over
  other windows no longer moves it, so borders and title bars no longer flash
  between active and inactive, and scrolling still works on any window.
  Settings › Windows & Multitasking › "Focus follows the pointer" brings back
  the previous behavior. The upgrade from 3.5 carries the title bars already
  built: nothing is downloaded or compiled on the computer.
- **New icons** in the ZETA RAYS style (dark tile, light stroke) for
  Backups, Disks, Disk Usage Analyzer, Document Scanner and Timeshift, which
  showed the colored GNOME ones. The Software Update icon in the Dock now has
  the same tile and size as the others.
- **Five new 4K wallpapers**: Blue, Purple, White, Green and Red pyramid,
  in Settings › Appearance and on the website; ZETA finds them by name ("set
  the white pyramid wallpaper"). The blue pyramid is the wallpaper of 4.0: the
  desktop of anyone who never chose a wallpaper, after installing or after the
  upgrade.
- **Dock:** clicking an app that is already open brings it to the front
  (restoring it if minimized) instead of opening another one; a dot under
  every open app; Move Left / Move Right in the right-click menu; adjustable
  space between icons. The calendar is readable in the light theme.
- **ZETA RAYS menu:** Favorites, your own order by drag and drop, new
  categories (Development, Games, Education & Science, Other), a grid that
  fits the screen.
- **Desktop icons:** label font and any color, reverse order, show or hide
  Home and Trash, hide single icons; when the desktop is full the extra icons
  go into one "+N" cell instead of piling up.
- **Windows:** after a monitor is unplugged its windows move to the main
  display; windows open at most at 92% x 84% of the screen but can then be
  resized beyond it; every monitor gets its own scale.
- **Settings:** a search field above the list of pages.
- **Notifications:** per-app rules (normal, no sound, history only, muted);
  the history is grouped by app and kept after a restart.
- **Battery:** a warning at 10% and a critical notification at 5% (laptops).

### Search and text recognition
- **Search:** filters for type, date and size (chips or `type:pdf`,
  `after:2026-01`, `size:>10M`), matches in bold, Space opens Quick Look,
  Office documents indexed, near-real-time updates when a file changes (on AC
  power only), a private index (0600), exclusions (`.noindex`,
  `~/.config/zeta/search-exclude`), a faster first index.
- **Text recognition (OCR):** picture and text side by side, export as a
  searchable PDF (`ocrmypdf`), "Document photo" mode (straightens and cleans
  phone pictures), Add Language, a Recognize Text button in Quick Look.
- **Quick Look:** PDF pages, Office text, archive listings, audio playback.

### ZETA AI
- **Four memory tiers: 8, 16, 32 and 64 GB.** The memory limits of the AI
  service follow the tier (they no longer block large models on 32 GB). 8 and
  16 GB keep Granite 4.2 3B and Qwen3 4B Instruct; 32 and 64 GB offer larger
  models as a one-click download.
- Context size, reply length and cache type follow the tier and the model;
  what a model can do (tools, reasoning, images) is read from Ollama.
- Settings › AI shows whether the AI runs on the processor or the graphics
  card, and the service memory limit.
- Quick answers follow the language of the question more reliably: an Italian
  question about memory got an English reply, and the Italian article "i" was
  counted as the English "I".
- "What processor do I have?" now names the processor, memory and graphics
  card, instead of listing the programs using the CPU.
- "Show me Files" (or another app) opens the app when it is closed, instead of
  answering that it is not open.
- Fixed: the confirmation window now closes when it expires (a late Allow did
  nothing); replies were cut at 220 words on every computer.

### Hardware
- Bluetooth audio, audio profiles of recent laptops, Vulkan and hardware video
  decoding (Mesa), more Wi-Fi firmware (MediaTek, Broadcom, Intel SOF),
  exFAT tools, network scanners and Document Scanner, printer setup helpers.

### Lighter
- ZETA WATCH and its notifications wake up only when something happens
  (inotify) instead of every 1-2 seconds; the health check runs every 5
  minutes; the Control Center audio and network views update only while
  open; the live session keeps a small journal in memory; timeouts on
  external commands that could hang.

## 3.5 — 2026-11-27

Upgrade from 3.0 without reinstalling: `zetarays-3.5-upgrade-{amd64,arm64}.run`.

### Added
- **ZETA WATCH: real-time security monitoring.** A light system service
  (`/usr/libexec/zeta-watch`, limited to 120 MB and 15% of a CPU) reads:
  - the journal: failed and successful SSH logins, wrong passwords at login,
    lock screen and administrator prompts, root sessions, refused sudo, new
    users, administrator rights given, passwords changed;
  - auditd: writes to the files of accounts, sudoers, PAM, SSH, autostart
    places and `/etc/ld.so.preload` (rules in
    `/etc/audit/rules.d/50-zeta-watch.rules`; changes made by apt and the
    account tools are not reported);
  - every minute: new open ports, the firewall rules, newly enabled
    services, programs running from temporary folders or deleted files,
    outgoing connections to unusual ports;
  - weekly: rkhunter, plus what the daily chkrootkit found that its
    reference run did not.
  Repeated events within ten minutes become one alert with a count. An
  address that fails the SSH password 5 times in 10 minutes is blocked for
  an hour (an nftables set): never this computer, never an address with an
  SSH session open, never the local network unless chosen. Alerts appear as
  notifications in every administrator's session, optionally read aloud,
  from the chosen level up. Settings › ZETA WATCH has every switch (turning
  a protection off says what is lost), the blocked addresses, a test alert,
  the history, and optional Suricata (installed on first use, recommended
  with 16 GB). The rules are tested with real log lines
  (`tools/tests/test_watch_rules.py`).
- **Settings › Users.** Add users (standard or administrator), change full
  name and password, give or remove administrator rights, rename or remove
  an account (keeping or deleting its files), and see who is logged in.
  `/usr/libexec/zeta-users` refuses removing the last administrator or your
  own account, never renames or removes a logged-in user, and never moves or
  deletes a home folder that holds protected data or another mounted disk.
  Every password field has the eye button.
- **Settings › Firewall & SSH.** The firewall on or off (with a warning),
  what it lets in, the SSH server (port 22) on or off, local network only or
  also from the internet, its status and a step-by-step check.
- **Settings › Startup Applications.** Programs that start at login
  (`~/.config/autostart`, started by `/usr/libexec/zeta-autostart`): add
  from the installed apps, turn off, remove.
- **Voices.** Italian: Sara, Nicola (new, male), Serena, Paola. English:
  Heart (new default, American), Michael (new, American, male), George
  (new, British, male), Lessac (the light voice used when memory is short).
  The new voices are Kokoro voices already inside the voice file of the
  system: nothing more to download, and an upgraded 3.0 gets them too. Every
  Kokoro voice is tested at build. Settings › AI › Voice: "ZETA speaks"
  Always, or Only when I ask (a speaker button under each reply).
- **ZETA looks things up in the documentation.** For a technical question
  about Linux ("what does systemctl mask do", "why does apt say permission
  denied") ZETA reads the manual page of the command from this computer
  (offline), and the ArchWiki page of the topic when web lookups are on,
  and shows them as sources under the answer.
- **Settings › AI › What ZETA did**: the history of the actions ZETA ran,
  with their result (passwords are never written there).
- **Three new 4K wallpapers**: Circuit core (the wallpaper of 3.5),
  Fortress and Watch, in Settings › Appearance, on the website and on the
  screenshots page; ZETA finds them by name ("set the fortress wallpaper").
  Circuit core is the desktop of anyone who never chose a wallpaper (and
  what "Reset" brings back) and the background of the login screen,
  darkened so the name and the password field stay readable. The lock
  screen stays black.
- **Settings › Desktop & Icons.** Icon size (32 to 96 px, or the Dock's),
  spacing, grid on or off, which side new icons fill and in which order,
  single or double click, names on or off with their size, lines, bold,
  color and contrast (soft shadow or a band behind the text), Sort By, an
  "Arrange icons now" button and Reset to default. Every change shows at
  once, without restarting the desktop. The right-click View menu writes
  the same file (`~/.config/zeta/desktop-look.json`).
- **Settings › Windows & Multitasking.** Programs reopen with the size and
  position they had when last closed, on the same display
  (`usr/lib/zeta/hypr/window_memory.lua`, unit-tested); "Forget saved
  positions"; focus follows the pointer on or off; "Bring every window
  back now"; the window shortcuts at a glance.
- **Protected data in the upgrade.** The upgrade records the folders listed
  in `/etc/zeta/protected-paths` before changing anything (names, sizes,
  dates, permissions, owners, a fingerprint of each file) and checks them
  afterwards, also after a rollback; it stops if a listed folder that is
  present cannot be read completely, and goes on when it is absent (a NAS
  that is off). It never writes under /home, /root, /srv, /mnt or /media:
  both the bundle builder and the upgrade stop if a planned file is there,
  and `rollback.sh` skips such paths. `sudo zeta-upgrade-verify` checks the
  folders again later.
- **Settings the upgrade must not change.** `/etc/zeta/upgrade-keep` (one
  path or folder under /etc per line, empty by default) lists system
  settings files to leave as they are; the new version is saved next to
  them as `.dpkg-dist` and the dry run lists them. Files the user changed
  are kept anyway.
- **The upgrade no longer reloads the firewall while the computer runs.**
  Its file starts with `flush ruleset`, so a reload also wiped the rules
  that Docker, a media server or a VPN had added, and a restart turned on
  a firewall the user had turned off. The new rules apply at the restart
  the upgrade asks for.

### Fixed
- Desktop icons lost their places. At startup the layout was computed on a
  guessed 1280x800 screen before the real size was known, and an icon whose
  saved cell did not fit was moved and its saved place overwritten; so did
  a smaller resolution or scale, a larger icon size (which also rearranged
  everything), and a file missing for a moment. Now nothing is placed until
  the real size is known, a cell that does not fit is only shown nearby
  (the saved place comes back with the old resolution), a renamed file
  keeps its place, and places of missing files are kept for 30 days.
- The desktop's right-click "Display Settings…" opened the Lock Screen page.
- Found by an independent security review of the new code, before release:
  - ZETA WATCH trusted the sender name of journal lines (any user could write
    a line "from sshd" with logger) and an SSH user name could carry a fake
    "from ADDRESS": either could get an arbitrary address blocked, this
    computer included. Lines of sshd, sudo, su, the account tools and the
    kernel now count only when the journal says they come from root (or the
    kernel), the address is the last one of the line, only literal IP
    addresses are blocked (never loopback, unspecified, multicast, reserved
    or link-local; the LAN only when chosen), and the block rule sits after
    "this computer" in the firewall.
  - Refused SSH keys no longer count as failed passwords (ssh tries every
    key of the agent), and a successful login forgets that address's
    failures.
  - ZETA WATCH saw package installs as finished while apt ran (the lock was
    opened for writing on a read-only system view), its counters had no
    limit, and a failing part could stop watching while the service stayed
    "active": now it restarts.
  - Users: a kept home folder of a removed account is renamed and closed, so
    a later account with the same number cannot own its files; "remove the
    files" acts only on /home/NAME; no account named like a group; when
    logind cannot be asked, rename and remove refuse.
  - Upgrade: a resumed run keeps the first run's record of the protected
    folders, a folder gone from a still-mounted disk is a loss (a NAS
    unmounted is "not reachable"), links are followed by the guard and by
    rollback.sh, and reading a file can no longer hang on a pipe.
- **The OVA imports in VMware.** It was made for VirtualBox only (OVF 2.0,
  which VMware's importer rejects). It is now OVF 1.0 with VMware's own
  additions (`tools/ova-vmware-compat.py`): hardware version, Debian 12
  64-bit guest, EFI, VMXNET3 network on arm64, 3D acceleration on, the
  VirtualBox sound card optional. VirtualBox imports it as before. Tested in
  VMware Fusion: import, start, desktop, network, self-test. On a Mac with
  Apple silicon, VMware's importer knows no Arm guest types: after import,
  set Settings › General › OS to "Debian 12.x 64-bit Arm" (or install from
  the ISO, which works as it is).
- The page shown without 3D acceleration also says how to turn it on in
  VMware.
- On a network that hands out no address (a cable without a DHCP server,
  a Wi-Fi not in range yet) the boot waited 60 seconds for the network and
  left a failed unit (NetworkManager-wait-online); it now waits 30 seconds
  and a timeout is not an error.
- Every ZETA WATCH desktop alert left a finished notify-send process behind
  (a zombie, reported by the self-test); terminals opened from Settings
  (Suricata install, SSH diagnosis and the other pages) stayed behind the
  same way until Settings was closed. Both are now reaped.
- The privacy text (in Settings) now describes ZETA WATCH
  (everything stays on the computer; only ClamAV signatures and, if turned
  on, the Suricata rules are downloaded), the ArchWiki lookup for technical
  questions and the history of what ZETA did.
- ClamAV: the always-running signature updater and the one-time update at
  boot started together and the second failed (a failed unit after every
  boot); the always-running one is off (18 MB of memory), Debian's timer
  updates the signatures at idle priority, and the live session no longer
  downloads 100 MB of signatures into memory.

## 3.0 — 2026-11-20

Images: `zetarays-3.0-{amd64,arm64}.{iso,ova}` on <https://zetarays.org>.
Upgrade from 2.5 without reinstalling: `zetarays-3.0-upgrade-{amd64,arm64}.run`.

### Highlights of 3.0
- **Upgrade in place from 2.5.** One file per architecture
  (`sudo bash zetarays-3.0-upgrade-ARCH.run`, or a double-click in Files):
  it checks the system, saves every file it replaces in
  `/var/backups/zeta-rays-2.5-DATE/` with a `rollback.sh`, installs the new
  packages and the pending Debian updates, then the ZETA RAYS files. Files,
  apps and settings stay; settings files changed by hand are kept (the new
  version goes next to them). `--dry-run` shows everything first. From 3.0 the
  ZETA RAYS updates have their own signed package source (docs/UPDATES.md),
  active only while it answers, so it never makes Software Update fail.
- **Screenshots and screen recording.** Print opens a toolbar (area, window,
  full screen, record an area or the screen, pick a color, timer, pointer,
  sound); Shift+Print captures the screen, Alt+Print the active window,
  Super+Shift+S an area, Super+Shift+R starts and stops a recording. Every
  capture is saved in Pictures/Screenshots and copied; its notification
  opens Edit (arrows, text, blur), Copy Text (OCR), Open Folder and Delete.
- **Clipboard history and emoji** like Windows: Super+V lists the last 100
  copies (text and images, passwords from password managers are never
  saved) and pastes the one you pick; Super+. inserts emoji with search.
- **Night Light** (Settings › Displays and the Control Center): warmer colors
  from sunset to sunrise (computed offline from the time zone), always, or
  at custom times, with a temperature slider.
- **Control Center quick settings**: Night Light, Do Not Disturb, Power Mode,
  Screenshot, Record and Clipboard. Do Not Disturb keeps critical
  notifications and shows a bell in the bar; the notification history is one
  click away.
- **Snap layouts**: Super+Shift+Left/Right for halves, Up to maximize, Down to
  restore; Super+Z opens the layouts (halves, thirds, quarters, centered).
- **Quick Look**: Space previews the selected file in Files and on the
  desktop (images, PDF, text, video, folders).
- **New Settings pages**: Power & Battery (power mode, battery health, screen
  off/lock/suspend times, power button), Keyboard & Mouse, Date & Time,
  Accessibility (screen reader, larger text, high contrast, zoom with
  Super+plus/minus, reduce motion), Storage (what uses the space, cleanup)
  and Backup (personal files with Déjà Dup, system snapshots with Timeshift,
  optionally before every system update). The sidebar is grouped and pages
  are built only when opened, so Settings opens faster.
- **ZETA reads the screen and your files**: "what's on my screen?",
  "translate what I'm looking at", and "Ask ZETA to Summarize" on a text,
  PDF or office file in Files (also `zeta summarize FILE`). All local.
- **New AI model for 8 GB and mini PCs: Granite 4.2 3B** (faster first
  word, all commands right, better Italian than Granite 4.0 Micro, which keeps
  working on upgraded systems until the new one is downloaded). Qwen3 4B
  Instruct stays for 16 GB, Granite 4.1 8B for large computers. Ollama 0.40.16.
- **Purple** joins the accent colors (and the account picture colors), with a
  purple logo wallpaper; new **Rays** wallpaper.

### Fixed
- arm64 installs could not install kernel updates: the Raspberry Pi firmware
  package's boot step failed on every computer that is not a Raspberry Pi.
  It is no longer in the image, and the upgrade removes it.
- ZETA's "open the packages settings" opened the default page.
- The panels follow every accent color: switches, check boxes, the focused
  search field and selected text kept the GTK blue. After switching between
  dark and light, a panel already in memory redraws its icons (the delete
  buttons in the clipboard history were invisible on the light card).

### Performance and cleanup
- The unattended-upgrades shutdown guard runs only while automatic updates
  are on; earlyoom never stops the lock screen, the login helper or audio, and
  stops a heavy browser tab before the whole browser.
- Two data-center firmware packages (about 200 MB) removed from the image.
- Dead code, unused icons and data removed (about 225 lines of Python,
  9 files); a `performance` self-test group reports memory, processes and
  services.

## 2.5 — 2026-10-25

Images: `zetarays-2.5-{amd64,arm64}.{iso,ova}` on <https://zetarays.org>.

### Highlights of 2.5
- **Local AI only.** ZETA answers only with models that run on the computer.
  The connections to online AI services, their API keys and the "ask an
  online service instead" offer are gone. The model
  server only answers on 127.0.0.1, requests to it never go through a proxy,
  and Ollama's own cloud features are switched off (`OLLAMA_NO_CLOUD=1`):
  its "-cloud" models are refused.
- **The model that suits the computer.** A profile per machine (8 GB, 16 GB,
  Intel N100/N150 low-power) with its list of models; Settings › AI shows the
  choice and offers the recommended model when it is missing (download only
  on click, after checking disk space and memory). When memory is short a
  smaller installed model answers that question, and ZETA says so.
  The image now includes two models: **Granite 4.0 Micro** (IBM, hybrid,
  2.4 GB in memory, the fastest writer of the two: used on N100 mini PCs and
  8 GB computers) and **Qwen3 4B Instruct** (the most natural Italian: used
  with 16 GB). **Granite 4.1 8B** is recommended on computers with 24 GB and
  8 threads. Chosen from 11 models compared on the same prompts (docs/AI.md).
- **A real memory.** Conversation, long-term memories ("remember that…",
  "forget…", "what do you know about me?") and reference material in one
  private SQLite file with full-text search (under a millisecond). Only the
  memories that match a question are sent with it. Settings › AI › Memory
  lists, deletes, exports and clears them, and sets how long the
  conversation is kept (30 days by default). `zeta --learn FILE` adds your
  own documents. The 2.1 history is moved in automatically.
- **Current facts without guessing.** A verified local reference (who is the
  President of the United States, Italy's President and Prime Minister, the
  Pope, each with the date it was checked) answers at once and offline;
  other current questions are looked up on Wikipedia when the search is on;
  otherwise ZETA says it cannot verify.
- **Text and voice together, by default.** The answer is read aloud while it
  is written, starting with the first sentence, in a female voice that
  matches the language of the question (Sara for Italian, Lessac for
  English). Pause, stop and "read again" under the input field; volume in
  Settings › AI › Voice. A voice turned off in 2.1 stays off.
- **Ollama 0.40.11** and every Debian package updated to the latest version.

### Fixed
- Installing from the live desktop ("Try ZETA RAYS OS", then "Install") could
  fail near the end with a package that could not be installed: with the
  network up, Debian's boot loader step installed GRUB from the internet,
  which did not fit the image. The step now uses only the installation
  medium, so the installation is the same with or without a network.
- "What is a CPU?" was answered with the current CPU usage instead of an
  explanation.
- The boot menu of the USB stick loaded no terminal font: one line of its
  configuration was not valid GRUB syntax. The build now checks every boot
  menu file with `grub-script-check`.

### Also in 2.5
- Copies of ZETA's own note that some models write back ("[Today: …]") are
  removed from answers and never read aloud.
- `zeta-diagnostics` reports the memory store (sizes only) and who can reach
  the model, instead of API keys.
- The image build checks every shipped model and its license; models are no
  longer downloaded during the build.
- The image build resumes correctly after a crash inside one of its steps
  (seen with the emulated amd64 build): the files a step installs from are
  put back before it runs again.
- The web lookup identifies itself with the release from `/etc/os-release`.
- New tests in `zeta-selftest ai`: local-only rules, memory store, memory
  commands, model profiles, smaller-model fallback, local reference, voice
  streaming.

## 2.1 — 2026-10-18

Images: `zetarays-2.1-{amd64,arm64}.{iso,ova}` on <https://zetarays.org>.

### Highlights of 2.1
- **Fast local answers on small computers.** The local model now reads only
  the new text of each question: the fixed part of the prompt never changes,
  the clock and the sources travel with the question, the conversation is
  shortened in blocks and sized to the speed of the computer, and the fixed
  part is prepared when the model is loaded. Measured on a virtual machine
  slowed to the speed of an Intel N100: first words in 1.2 to 3 seconds
  (a question with a Wikipedia lookup: about 6 seconds), where a few
  questions into a conversation it used to take 30 to over 60 seconds.
- **A smarter local AI.** ZETA now runs Qwen3 4B Instruct (2507, Apache-2.0)
  instead of Llama 3.2 1B. In our benchmark (commands, Italian and English
  answers, use of sources, conversation memory) it understood 10 of 10
  commands against 3 of 10, remembers what was said earlier in the
  conversation and answers in correct Italian. It needs about 3.7 GB of
  memory while loaded: on 8 GB computers it is loaded when you ask and
  released after a few minutes; with 16 GB it stays ready.
- **Current facts, honestly.** ZETA knows today's date and time and says when
  its knowledge may be out of date instead of presenting old facts as current.
  "Search the web for current information" (Settings › AI, on by default)
  looks questions about current facts up on Wikipedia and shows the sources
  under the answer. Only the question is sent; with the search off ZETA says
  it cannot verify instead of giving an old name as current.
- **ZETA never switches service on its own.** If the local model is not
  available, nothing is sent to an online service: ZETA says so and offers it.
  Stop really stops the answer; every request has time limits; one failed
  request no longer blocks the next; the conversation kept in memory is
  bounded. Errors from online services say what happened (invalid key, no
  credit, too many requests with the waiting time, model not available).
- **Software Update** in Settings: check, see what changes and how much to
  download, install with progress, cancel, restart when needed, last update.
  Built on PackageKit with the administrator password asked by PolicyKit;
  waits when another program is installing, checks disk space, repairs an
  interrupted installation. Security updates install automatically on new
  installations (Debian-Security only, switch in the same page).
- **ZETA RAYS Monitor stays calm when the system is healthy.** Four levels
  (system OK, note, attention, error), red only for real errors. Each failed
  service is explained in plain words, with its log, "Try Again" and
  "Dismiss"; services for hardware the computer does not have, jobs that
  failed once and will run again, and failures already recovered are no
  longer reported as errors.
- **Windows can never get lost.** The window guard now also brings back
  windows left on an unplugged display, untitled windows and dialogs placed
  off screen, programs that keep moving themselves out, full-screen windows
  (SUPER + SHIFT + W) and windows bigger than the screen; it never pulls a
  window you are dragging. Minimized windows are found again after a crash,
  and without title bars a "Windows" button in the bar lists every window.
- **Files like on other systems.** Thunar has view buttons (icons, detailed
  list, compact list), zoom, thumbnails and a remembered view per folder.
  "Open With" on the Desktop and in Thunar now lists AppImages and programs in
  /opt; drag a file onto an app icon on the Desktop to open it with that app,
  or onto a folder to move it inside.
- **New wallpaper: Goddess**, in Settings › Appearance and on the website.
- **A new Italian voice: Sara.** ZETA reads its answers in Italian with
  Sara (Kokoro-82M, Apache-2.0), clearer and more natural than before;
  Serena and Paola remain in Settings › AI › Voice, English keeps Lessac.
  The text is prepared for reading (numbers, times, dates, units, links and
  formatting), the first word is never cut, and the speed can be chosen.
  Sara needs about 300 MB while speaking; when memory is short, Serena reads.
- **Answers in your language.** Quick answers, confirmations and notes now
  follow the language you write in (Italian or English); Settings › AI ›
  Reply language can keep every answer in the system language.
- **Source code fully in English.** The words and phrases ZETA understands
  in Italian moved from the code to data files; the code, comments and
  documentation are in English.

### Fixed
- Windows flickered, pulsed or wobbled on real computers (seen on an Intel
  N100 mini PC). The causes found and removed: the opening animation really
  resized each window frame by frame from 90% to 100% (now windows only fade
  in and out, with no change of size or position); ZETA's own moves and
  resizes were animated (now instant, and a window one or two pixels off the
  edge is left alone); Hyprland's colour management, its experimental 16-bit
  buffer and the content type sent to the monitor were on, which changed how
  GTK apps draw and could make the monitor switch its picture mode (all off:
  plain sRGB, nothing is lost without HDR content). A desktop component that
  crashes right after starting no longer appears and disappears forever, and
  the bar is restarted only for a certain duplicate.
- Blender downloaded from blender.org and started directly drew a smaller
  interface at fractional display scales (a Blender limitation on Wayland);
  ZETA now reopens it through X11, as its own launchers already did.
- Virtual appliance (OVA): the backports package source was missing, so
  Hyprland and its libraries could not receive updates.
- The right-click menu of a minimized window in the bar did nothing.
- A launcher (.desktop file) copied onto the Desktop ran on double-click
  without asking; now an unknown launcher asks once before running.
- The text editor flickered after switching its page between white and black
  from its own menu; the choice now becomes the page color only.
- Search, launcher and power menu kept the theme of the login.
- Changing the theme could end the session (introduced while renaming the
  source in English, fixed before any release).
- "Open With" missed apps installed by the user; the desktop could not take a
  folder dragged from the file manager.
- The weekly health check notified about the same failed service every hour.
- Settings › AI claimed tool support for one online service that it did not use, which prevented streaming.

### Upgrades
- Ollama 0.40.3; Debian 13 packages updated at build time; new packages:
  PackageKit 1.3.1, unattended-upgrades, ONNX Runtime 1.21 (for Kokoro).

### Known limitations
- Dragging a file onto an icon of the Dock (Waybar) is not supported.
- Configuration files you changed by hand (for example hyprland.lua) are kept
  and do not get the 2.1 improvements; unchanged ones are updated at login.
- Web search uses Wikipedia: news, prices and weather often cannot be
  verified, and ZETA says so.
- VMware: the OVA is made for VirtualBox and VMware's importer rejects it
  (OVF 2.0 elements). Extract the disk from the OVA (it is a tar archive),
  attach it to a new VM (EFI, NVMe) or install from the ISO, which works in
  VMware Fusion as it is.
- With 768 MB of memory the system starts but stops at the
  login screen (the desktop needs more). 8 GB are recommended for the AI.
- The desktop needs 3D acceleration; without it ZETA RAYS says so and
  explains how to turn it on (the live USB stick opens the installer).
- GRUB prints three harmless "syntax error" lines on the serial console at
  boot (also in 2.0); the boot is not affected.
- Flicker of the whole screen on some monitors and graphics cards could not
  be reproduced in virtual machines: docs/FLICKER-TESTS.md explains how to
  find the cause on the affected computer.

## 2.0 — 7 October 2026

Images: `zetarays-2.0-{amd64,arm64}.{iso,ova}` on <https://zetarays.org>.

### Highlights of 2.0
- **ZETA RAYS Monitor reports services honestly**: running, completed,
  stopped, not applicable (skipped by its own condition, such as Bluetooth
  without an adapter), attention (a periodic job that failed) or failed;
  only a failed service turns the status red. Root cause of a recurring
  "failed service": the daily chkrootkit scan tried to mail its report to
  root, but no mail server is installed (`mail: not found`, exit 127); the
  report now goes to the journal and the first scan becomes the reference,
  so later scans report only real changes.
- **Folder colors**: right-click a folder › Folder Color (red, white, green,
  blue, purple, default), on the Desktop (the whole folder in color) and in
  the file manager (a colored dot); stored as file metadata, kept after a
  restart, nothing inside the folder changes.
- **English source**: every comment, docstring, developer message and
  developer document is in English (checked by `tools/check-italian.py` in
  CI); Italian stays only in the translations and in Italian data such as
  voice commands. Website and Italian translation use "click" consistently
  (see `docs/GLOSSARY.md`), and "Support" replaces "Donate".
- **Windows always within reach**: a window moved off the screen by its
  program, larger than the screen, or left outside after a display was
  unplugged or changed comes back with its title bar and buttons inside the
  usable area (above the bar), inside Hyprland itself, without fighting a
  window you are dragging and without loops when a program refuses a size.
  SUPER + SHIFT + W brings every window back. Root cause of the X11 case:
  Hyprland computes a move or resize as a difference from the window's
  reported size but applies it to its own layout box, which a program that
  resized itself had left behind (a first resize could even give negative
  sizes). Menus of the bar (Dock, Mail, minimized windows) now open on the
  display under the pointer and always inside it.
- **Settings > Displays**: resolution (native marked), refresh rate, scale
  (only values Hyprland accepts and that leave a usable desktop),
  orientation, brightness of a laptop panel, a drag-and-drop map, join,
  mirror or a single display, main display, Identify, details. Apply checks
  the real state and asks to keep the change, reverting by itself after 15
  seconds; settings are remembered per display (make, model, serial). The
  bar and the wallpaper follow a display that moved (Hyprland left them at
  the old position).
- **Lock screen plain black** on every display, also when waking from sleep:
  sleep now waits until the lock is on screen; no wallpaper and no logo on
  the lock and login screens.
- **Account picture**: a plain circle in one of the four accent colors
  (blue, red, green, white), by default the accent color and following it;
  one palette for Settings, the picture and voice commands ("red" was a
  different red when spoken).
- **Text editor without flicker**: a white or black page no longer forces
  the whole editor into the other theme (the window was drawn half light,
  half dark and switched between the two); only the text colors change.
  Changing it no longer reloads the whole desktop.
- **Settings fit small screens**: the sidebar scrolls (the window used to
  need 704 px of height and its title bar could end up off the screen).
- **Boot menu redesigned** (USB stick on BIOS and UEFI, and the installed
  system), one style everywhere: black, the ZETA RAYS mark, entries in a
  column at a normal size, the chosen one marked by a subtle band with a
  thin blue bar instead of a bright box. GRUB now runs at the screen's own
  resolution on real computers (1920x1080 or the closest; it used to fall
  back to a stretched mode with oversized, blurry text) and at 1280x800 in
  virtual machines; the BIOS menu moves from 640x480 to 1024x768. The
  "safe graphics" entry starts exactly like the normal one.
- **Separate Network and Sound menus** in the bar: the network icon opens
  only network items (Wi-Fi switch and networks, Ethernet, Internet status,
  VPN, Network Settings), the sound icon only sound items (volume, output
  devices, microphone and input devices, Sound Settings). The clock and the
  battery open the Control Center (quick toggles, brightness, battery).
- **"Blender (missing)" fixed at the root**: moving a "Send to Desktop" link
  no longer creates a broken copy (the drag handed over the link's target
  instead of the link); program entries copied, pasted or dropped from
  /opt or Downloads are rewritten with full paths; launchers left broken by
  earlier copies repair themselves; programs unpacked in /opt with a
  desktop entry (Blender from blender.org) appear in the app menu by
  themselves, named with their version when the packaged one is also
  installed, and always start the right copy.
- **Blender from blender.org opens at the right size**: from the menu, the
  Desktop and the Dock it starts like the packaged Blender (X11), which
  sizes its interface from the real screen DPI. Started directly from its
  folder it runs on Wayland, where its window was born at 320x240: the
  window rule did not expect the "LTS" in "(Unsaved) - Blender 5.2.2 LTS".
  Verified with the real Blender 5.2.2 LTS.
- **Account**: Settings > Account with your name and a round picture (a
  .jpg or .png photo, or a circle in an accent color), shown in the account
  menu, on the lock screen and at login.
- **SSH from the internet that stays on**: the choice is synchronized into
  the firewall set (remote_access = { 22 }) after every start and every
  firewall reload; zeta-ssh diagnose checks the whole chain line by line and
  warns about other firewalls (iptables).
- **Boot menu a little smaller and finer**: Roboto 16 px entries, 13 px
  hints, a smaller mark.
- **Lock screen guard**: a lock program that died but was not yet reaped
  (zombie) no longer counts as running, so the lock comes back by itself;
  desktop portals started too early are restarted at login.
- **Disk encryption prompt you can see**: with an encrypted disk the boot
  screen shows a password field with a lock and one dot per character (the
  prompt used to be invisible on a black screen).
- **Show / hide password** on the login screen (eye icon).
- **Desktop icons arranged your way**: Home and Trash move like every other
  icon; right-click › View › Align to Grid (on) or free placement anywhere;
  icons arranged from the left (like Windows) or from the right (like
  macOS); small, medium or large icons; Clean Up Icons snaps them to the
  nearest cells keeping your layout. A shorter desktop menu that always fits
  on screen.
- **Programs dropped on the Desktop become shortcuts**: dragging an AppImage
  (or a menu entry) from the file manager creates its Desktop icon instead of
  copying a gigabyte-sized file; New › App Shortcut… lists every app,
  AppImages included. AppImages show their own icon in the file manager.
- **No Debian look anywhere**: the Synaptic welcome window and Debian logo,
  the blue fallback colours of the boot menu, the kernel line at text
  logins, leftovers of Debian's installer and the generic file manager
  sidebar icons are replaced by ZETA RAYS ones; Debian's artwork packages
  can no longer be installed by accident.
- **AI up to date**: Ollama 0.40.3; current fast default models for the
  online services of that release (verified on 7 October 2026). Requests
  adapted by themselves to each model, and a model that disappeared was
  replaced automatically. The local model uses
  less memory (8-bit context cache) and no longer waits for the network at
  boot.
- **Faster and lighter**: Python precompiled (every ZETA app starts sooner),
  a faster live image (zstd), no maintenance jobs filling the RAM of the
  live session, protection against freezes when memory runs out (MGLRU), no
  icon rebuilding at every login (one second less), lighter window effects,
  and Firefox without telemetry, Pocket or sponsored content.
- **A natural voice for ZETA**: Piper neural text-to-speech, entirely on the
  computer (Paola in Italian, Lessac in English, high quality); espeak-ng
  stays only for the other languages. Speech recognition (Vosk, Italian and
  English) now ships inside the image instead of being downloaded during
  the build (a network hiccup could leave an image without voice).
- **Font library** (Settings › Fonts): every font shown in its own typeface,
  search, a sample text you can change, Add Fonts… (or drop font files on
  the page) and removal of the fonts you added (to the Trash).
- **Several keyboards** (Settings › Language & Region › Keyboards): add up to
  four layouts (Italian, English US, English UK...), choose the default,
  switch with Alt+Shift or with the new indicator in the bar (IT, US, GB),
  applied at once without logging out.
- App launcher: only whole rows are shown, with an arrow to the next page
  when there are more apps (the last row used to be cut in half).
- Search says "No results for ..." instead of repeating the hint.
- `zeta --help` prints the usage; `zeta --status` columns aligned.
- Faster everything: live-build's own clean-up removed all precompiled
  Python and the icon caches from the image; both are rebuilt at the end of
  the build now (every Python program and GTK app starts sooner).
- No Debian wording in the ZETA RAYS apps ("System package (APT)", "not a
  valid .deb package"...).
- Installer: the steps in the sidebar follow the chosen language (they
  stayed in English), lists and menus use the same large Roboto text as the
  rest, and the installation screen is translated.
- Blender (also the version from blender.org) opens its main window large.

### English-only source
The whole source is now in English: commands, helpers, services, file and
folder names, desktop entry IDs (`org.zetarays.Impostazioni` is now
`org.zetarays.Settings`), environment variables, identifiers, comments and
developer messages. Italian remains only as translation data (`po/it.po`,
`*.it.md`, `Name[it]=` entries, Italian voice and text command patterns).
There are no Italian aliases left: scripts that call the old names must use
the new ones.

Renamed commands:

<!-- i18n-data-begin: old Italian command names, quoted on purpose -->
| Old | New | Old | New |
|---|---|---|---|
| `vedi` | `zeta-view` | `zeta-prove` | `zeta-selftest` |
| `zeta-ai-precarica` | `zeta-ai-preload` | `zeta-regione-radio` | `zeta-radio-region` |
| `zeta-appimage-anteprima` | `zeta-appimage-thumbnail` | `zeta-riduci` | `zeta-minimize` |
| `zeta-aspetto` | `zeta-appearance` | `zeta-ripara-avvio` | `zeta-repair-boot` |
| `zeta-barra` | `zeta-bar` | `zeta-ripresa` | `zeta-recovery` |
| `zeta-benvenuto` | `zeta-welcome` | `zeta-salute` | `zeta-health` |
| `zeta-cerca` | `zeta-search` | `zeta-schermi` | `zeta-displays` |
| `zeta-controllo` | `zeta-control-center` | `zeta-scrivania` | `zeta-desktop` |
| `zeta-copia-amministratore` | `zeta-admin-copy` | `zeta-scrivania-apri` | `zeta-open-desktop-folder` |
| `zeta-diagnosi` | `zeta-diagnostics` | `zeta-selettore` | `zeta-switcher` |
| `zeta-emergenza` | `zeta-emergency` | `zeta-sfondo` | `zeta-wallpaper` |
| `zeta-energia` | `zeta-power-menu` | `zeta-sicurezza` | `zeta-security` |
| `zeta-finestre` | `zeta-windows` | `zeta-sistema` | `zeta-system` |
| `zeta-impostazioni` | `zeta-settings` | `zeta-sorgenti-apt` | `zeta-apt-sources` |
| `zeta-incolla-amministratore` | `zeta-admin-paste` | `zeta-spazi` | `zeta-workspaces` |
| `zeta-installa` | `zeta-install-system` | `zeta-ssh-installato` | `zeta-ssh-installed` |
| `zeta-installa-programma` | `zeta-install-program` | `zeta-ssh-sincronizza` | `zeta-ssh-sync` |
| `zeta-lingua` | `zeta-language` | `zeta-tastiera` | `zeta-keyboard` |
| `zeta-pacchetti` | `zeta-packages` | `zeta-terminale` | `zeta-terminal` |
| `zeta-pannello` | `zeta-panel` | `zeta-testo` | `zeta-text-capture` |
| `zeta-posta` | `zeta-mail` | `zeta-verifica-avvio` | `zeta-verify-boot` |
| `zeta-predefinita` | `zeta-default-app` | `zeta-vigila` | `zeta-watchdog` |
<!-- i18n-data-end -->

Subcommands and options follow the same rule (for example `zeta-ssh stato`
is now `zeta-ssh status`, `zeta-ssh diagnosi` is `zeta-ssh diagnose`).

User settings from an earlier version are converted automatically, once, at
the first login and before the desktop starts (`/usr/libexec/zeta-migrate-user`):
configuration files and keys under `~/.config` (for example `scrivania.json`
becomes `desktop.json`, `schermi.json` becomes `displays.json`), Hyprland
shortcuts, the Dock, desktop entries and file manager actions that referred to
the old names. Configuration files you never changed are replaced with the new
ones; a saved key for a custom AI service is re-encrypted under its new name. A
copy of every changed file is kept in `~/.local/state/zeta/migration-backup/`.
The network update script (`update-network-zeta-rays.sh`) writes the firewall
files with the new set names. Nothing has to be done by hand.

### New
- **English by default, your language everywhere.** The USB stick and the
  live session start in English with a US keyboard. The installer sets the
  language, keyboard and time zone of the installed system, and Settings ›
  Language & Region changes them later: language, regional formats (dates,
  numbers, currency), keyboard layout (optionally together with US English,
  Alt+Shift switches) and, for Chinese, Japanese and Korean, the input method
  (Fcitx 5: Mozc, Pinyin, Chewing, Hangul; Ctrl+Space). 35 languages are ready
  without the internet, with fonts for every script, Firefox and text
  recognition (OCR) in each of them, and Thunderbird in all but Bengali,
  Hindi and Persian (Debian has no translation). The ZETA RAYS apps are
  translated into English and Italian; with other languages they stay in
  English rather than mixing languages.
- **Where is it?** `zeta-app find NAME` and ZETA ("where is Blender?", "which
  command launches Firefox?", "which package provides git?", "find my
  AppImages") list every installation of a program (APT, Flatpak, AppImage,
  /opt...), its launch command, executable, desktop entry, package, version,
  whether a command is in your PATH, and related system services. With
  several installations of the same app ZETA asks which one to open ("open
  Blender Flatpak").
- AppImages live in ~/Applications (Downloads and the Desktop work too).
- AppArmor profiles are loaded, as on a standard Debian installation
  (Security now shows app isolation as active).
- **ZETA**, local AI assistant (Ollama, llama3.2:1b) with optional online
  services of the user's choice and automatic fallback to the local model
  without internet.
- Bar menus (logo, search, network, sound, power) open instantly.
- Remote access (SSH): on by default once installed, from the local network
  and from the internet (rate-limited, root never allowed); off in the live
  session and the OVAs. `zeta-ssh` with `status`, `config`, `diagnose`.
- Firewall in three classes: LAN ONLY, REMOTE ENABLED, DISABLED.
- Firefox start page: zetarays.org online, a local copy of the site offline.
- The USB stick starts in English; the language is chosen in the installer.
- Eight 4K wallpapers.
- Printers: a new Settings › Printers page finds Wi-Fi, wired and USB
  printers on its own, adds them with one click (driverless IPP Everywhere,
  or the right driver for HP, Epson and Brother), prints a test page and
  can add a printer by its IP address.
- File manager: "Paste here as administrator" and "Open as administrator"
  for system folders such as /opt (asks for the password).
- One application registry for the whole system: the app menu, the Dock,
  search, the desktop and ZETA show the same apps with the same name and
  icon, from APT, Flatpak, AppImage or /opt.
- Right-click on an app (menu or search): open, open file location, add to
  the desktop or the Dock, information (source, version, package or Flatpak
  ID, executable, .desktop file, folder, architecture), remove from the menu,
  uninstall. System apps (ZETA, Files, Terminal, Settings...) are protected.
- Flatpak with Flathub ready; AppImages put in Applications or Downloads join
  the menu by themselves, with name and icon read without running them.
- Double-click a .deb or a .flatpakref to install it: what will be added,
  password, result, "Open" and "Add to Dock". Uninstalling never removes
  system components and cleans the desktop and Dock links.
- Change the icon of any app (right-click › Change icon…): the new icon is
  used everywhere, menu, Dock, search, desktop, Ctrl+Tab, and can be reset.
  Apps removed from outside (Synaptic, terminal) lose their Dock and desktop
  links by themselves; Dock icons follow app updates.
- Connect to a server: shared folders of Windows PCs, Macs and NAS (SMB),
  SSH (SFTP), FTP, WebDAV, NFS and older Macs (AFP), local or remote.
  Servers on the local network are found by themselves; favourites also
  appear in the file manager; passwords can be remembered in the keyring.

### Fixed
- **Panels kept the theme of the login.** Search, the app launcher and the
  power menu stay in memory to open instantly, and they kept the light or
  dark theme and the accent color they started with until the next login.
  They now reload their colors when they open, if the theme changed.
- **AppImage icons duplicated on the Desktop.** An AppImage was identified by
  its file path: moving, renaming or updating the file made it a "new" app,
  broke its Desktop shortcut and put a second icon next to it. Apps are now
  identified by the desktop entry they ship; the menu entry, the Desktop
  shortcut and the Dock follow the file, and an AppImage file on the Desktop
  shows its app name and icon instead of a generic one.
- An AppImage whose file name contains "%" (e.g. "App%20Name") never appeared
  in the menu.
- The desktop keyboard was always Italian, whatever the installer set.
- Wi-Fi on/off, firewall, volume and printer states were read from the text
  of system tools in the system language: in Italian some were always wrong
  ("abilitato" is not "enabled"). They are now read in a language-independent
  way.
- A broken Desktop shortcut showed a technical file name; it now shows the
  app name marked "(missing)".
- Settings › Language & Region, the AI page and other screens no longer
  depend on the text of buttons to know their state.
- Kernel panic in virtual machines with little memory (VMware Fusion, 768 MB):
  the boot archive (initramfs) went from 115–134 MB to 46–64 MB.
- The bottom bar could appear two or three times.
- Window title bars missing after a Debian library update.
- Wi-Fi said "wrong password" for a correct password (Vodafone Station).
- The first Firefox launch without internet showed an error page.
- Programs opened in a tiny window (file manager 640x480): main windows
  now open at a comfortable size, dialogs keep their own.
- Desktop: "Change icon" did nothing (both from the menu and from
  Properties).
- Desktop: links to programs in /opt (e.g. Blender, made with "Send to ›
  Desktop") did not start and had no icon.
- Network printers could not be added without a driver: ".local" names
  were not resolved.
- The clock could be two hours off (VMware Fusion, or next to Windows): the
  time is now synchronised from the internet, and from the host in VMware.
- The "3D acceleration not available" screen could open squeezed in a corner.
- Blender (official build) could open in a tiny window: Hyprland dropped the
  "start maximized" request made before the window appeared. Fixed in our
  Hyprland build, for every program that asks for it.
- Search: your own files could be missing from the results, pushed out by
  system files (/usr/bin, /usr/libexec...). Now your files come first, even
  ones created a second ago, each with the icon of its type; outside your
  home only external disks, /opt and /etc are shown.
- Search: one file with a non-UTF-8 name (old zip archives, Windows disks)
  stopped the content index for good; such files are now skipped.
- The search index timer of new users pointed to a file that did not exist.
