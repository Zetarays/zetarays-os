# ZETA RAYS OS 5.0: release notes

ZETA becomes someone you talk to. She answers aloud, remembers what matters,
knows today's facts and acts on the whole computer. Everything still runs on
your computer: no account, no online AI service, and nothing leaves the
computer unless you ask for something that needs the internet (the full list
is in Settings › About › Privacy).

## What's new

### Talking with ZETA

- **Voice conversation**: `Super + J` (or the headset button in ZETA's
  window, or `zeta --talk`). ZETA answers aloud and listens again by herself;
  a goodbye, 12 seconds of silence, Escape or the key again end it. The key
  while she speaks stops her and she listens at once.
- **"Hey ZETA"** (optional, off by default): Settings › AI › Voice. While the
  switch is off nothing listens.
- **New voices**: Giulia, Chiara, Marco and Luca (Kitten TTS 2 Mini), next to
  Sara, in Settings › AI › Voice.
- **ZETA's face**: thousands of particles. At rest they drift and gather
  into the ZETA RAYS symbol; when she listens they ripple, when she thinks
  they become a network, after an action they take its form (a shield, a
  folder, a terminal, a check mark or a cross). While she speaks they become
  an oscilloscope that follows her voice, across the whole screen in ZETA
  mode. They react to what you write and ask: while you type, the form of
  what you are writing (a folder for "create a folder", the sky for the
  weather) and a ring of light at every key; while she thinks, the form of
  your question (Saturn for a question about Saturn). They stay alive while
  ZETA is in view, at a calm pace at rest, and stop only when she is hidden;
  nothing is ever cut at the sides. The particles take the accent
  color chosen in Settings › Appearance (White makes them silver), at once,
  also while ZETA is open. **ZETA mode** (`Super + Shift + J`, F11) is the
  same window in real full screen, with what she opened and what she did; a
  window that opens (also one she opens) comes in front and ZETA leaves full
  screen, so nothing stays hidden; F11 gives her the whole screen again.
- **Happy and sad**: when something goes well or she has good news, the
  colors warm up and her voice is a little brighter and quicker; when
  something fails or she is sorry, the colors cool down and she speaks
  lower, slower and softer. With the light Piper voice the tone stays the
  same.
- **First start and good morning**: at the first login ZETA introduces
  herself in a few short steps (name, Wi-Fi, town for the weather, memory,
  the three keys). On the first login or unlock of a new day she greets you
  with the weather and today's reminders, and offers to reopen what you
  were doing.
- **Character and memory**: ZETA is warm and direct, and remembers what
  matters by herself (your name, your town, your preferences). Settings › AI
  › Memory › "What I know about you" shows everything, and each item can be
  deleted. "Forget everything" deletes it all.

### Knowing and organizing

- **Today's facts**: the weather for the town you name (Open-Meteo), the
  news from the feeds you choose, Wikipedia, and reading or summarizing a web
  page whose address you give. One switch turns all of it off.
- **Reminders, timers, alarms and notes**, by voice or text, in English and
  Italian, without the model: "remind me at 5 to call Marco", "wake me up at
  7", "what do I have tomorrow?". They survive a restart and cost nothing
  while they wait.
- **Your documents**: "in which document do I talk about the mortgage?"
  answers from the files you already have, with the file and the page.
- **Search by meaning**: "lease contract" also finds the file that says
  "rental agreement", and an Italian query also finds English documents. The
  computer prepares it only on AC power while the screen is locked; nothing leaves the
  computer (Settings › AI).
- **Search** (`Super + S`) reads the words inside your files from the first
  login, answers sums, conversions and dates, and understands "pdfs from
  yesterday".
- **Photos and calendar**: the new Photos app shows your photos by month;
  ZETA's reminders and events can appear in GNOME Calendar (installed when
  you ask).

### Doing things for you

- **Your own text**: select text anywhere and ask "correct this", "make it
  shorter", "translate it into English". `Super + D` dictates into any
  window, `Super + R` reads the selection aloud.
- **Email drafts**: "write an email to Anna about the invoice" opens a draft
  in the mail program. ZETA never sends: you read it and send it.
- **Settings by voice**: text size, accent color, night light, Do Not
  Disturb, keyboard layout and more, each with Undo.
- **What ZETA did, and Undo**: "what did you do today?" and "undo" for moves,
  renames, settings, windows and more.
- **Pick up where you left off**, and **scenes**: a name for a set of apps
  that ZETA opens together on their workspaces.
- **Explain and repair**: "why is the computer slow?", "why doesn't the
  Wi-Fi work?", with fixes you approve.
- **Tidy a folder**: "tidy up my Downloads" shows a plan first and moves
  nothing until you say yes; Undo puts everything back.
- **ZETA sees** (optional download, about 3.3 GB): "what's on my screen?",
  "describe this image", "what does this error say?".

### ZETA at work

- **Plans in one sentence**: "create the folder trip on the desktop and then
  open it", "open Firefox, turn up the volume and then mute the
  notifications". Up to six steps; ZETA shows each step with a tick or a
  cross and stops at the first failure. When a step needs your confirmation,
  one card lists the whole plan. "Undo" undoes the whole plan; "undo only
  the second" undoes one step.
- **Follow-ups**: right after a command, "close it", "do it again", "Firefox
  too" or, after the weather, "and tomorrow?".
- **Without the model**: "open Firefox and go to wikipedia.org" (two steps),
  "what time is it in Tokyo?" (the system's time zones: nothing goes
  online), "what's my name?" (from her memory: never made up), "who created
  you?" ("My creator is Francesco Megna.").
- **ZETA's hands**: ZETA presses buttons and menus and fills fields in the
  open program. "Press Send", "write example.org in the address bar and then
  press Enter", "what can I press?", "press Escape". Buttons that send, buy,
  pay or delete are always confirmed, and the card names the real button.
  Password fields, the lock screen and password prompts are never touched.
  "What's on my screen?" reads the text of the window itself before falling
  back to reading the picture.
- **Terminal**: type a command as you would in a terminal ("ls -la",
  "cd Documents", "df -h") or ask "ping google.com", "how much disk space
  is left?", "scan my network". Commands
  that change the system ("update the system") ask first, then open a
  terminal where you type your own password. Scans are limited to this
  computer and the local network.
- **Mail**: "do I have new email?", "read Marco's email", "reply to it".
  ZETA reads the mail Thunderbird already downloaded and writes the reply
  as a draft; she never sends.
- **Network administrator**: "is my network safe?" checks the firewall, the
  open services and the attempts from outside; "who is connected?" lists the
  devices at home; "block 203.0.113.5 for an hour" blocks one internet
  address, with Undo. The local network (NAS, printers, media servers) is
  never blocked by default.
- **Safe by design**: if, after your confirmation, a step finds a different
  button, target or window than the one on the card, ZETA asks again. She
  types only into the window she found, only while it is in front, and never
  while the screen is locked. "Undo" on a field puts the old text back only if
  nobody typed there since, and no typed text is ever written to disk. Buttons
  such as OK, Yes, Allow, Replace or Close without saving are confirmed too.
  Commands that would start other programs, scans outside the home network
  and Wi-Fi passwords go to a real terminal or are refused; a command that
  never stops printing is stopped, and command lines never reach the logs.
  "Unblock everything" is always confirmed. In guest mode the terminal, firewall
  changes, the security log and the lists of the home network's devices,
  ports and connections are closed; only the overall "am I safe?" check
  still answers. When you say "no" to a confirmation,
  ZETA is not sad: nothing went wrong.

### The system

- **Live captions** of what the computer plays (`Super + C`), optionally
  translated by the local model.
- **Phone link** (Settings › Phone): KDE Connect, installed when you ask;
  send files, ring the phone, see its battery and notifications. Local
  network only.
- **Windows programs**: a double click on a `.exe` installs Wine when you ask
  and runs the program in its own space.
- **Restore points** before every system update (Settings › Backup), with
  Timeshift; personal folders are never touched.
- **Battery charge limit** (Settings › Power & Battery), **fingerprint
  sign-in** (Settings › Account), **game mode**.
- **Screen time and parental controls** (Settings › Screen Time, Settings ›
  Users): daily limits, allowed hours, blocked apps and an optional family
  web filter.
- **On-screen keyboard** for touch screens and **Wi-Fi hotspot** with a QR
  code (Settings › Wi-Fi & Network).
- **Privacy**: a sign in the bar while a program uses the microphone, the
  camera or shares the screen; **guest mode** for when someone else uses the
  computer; Settings › Privacy lists what leaves the computer, generated from
  the real switches.

### Safer and lighter
- **Hotspot guests stay guests**: devices on your hotspot reach the internet
  only, never this computer or the other devices at home (NAS, printers,
  media servers).
- **Restore points leave your shares alone**: shared folders, network and
  external disks are never copied into a restore point, nor overwritten when
  you go back to one.
- **Lighter on 8 GB**: ZETA's heavy background jobs never run together, and a
  search by meaning uses about 20 MB of memory however many documents you
  have.

## Behaviour changes

- "Remind me to ..." / "ricordati di ..." followed by a verb now creates a
  reminder (ZETA asks when) instead of a memory. "Note that ..." saves a note.
- A weekday and a date that do not match ("Friday, December 12" when the
  12th is a Saturday) are asked back instead of taking the date silently;
  answering "Saturday" picks the day of that week.
- An alarm with a bare morning hour ("wake me up at 7") said in the
  afternoon is the next morning.
- Simple commands are understood by one engine only (the agent); the old
  recognizer of 4.x is gone. The same commands keep working.
- The sphere of 4.x is replaced by the particles. New keys: `Super + J`,
  `Super + Shift + J`, `Super + D`, `Super + R`, `Super + C`. No existing key
  changed.
- The installer's Partitions page has no preselected choice: pick Erase disk,
  Install alongside, Replace a partition or Manual partitioning; Next stays
  off until you do.
- Users upgrading from 4.5 see ZETA's welcome once.
- Restore points are on for new installations; after the upgrade from 4.5
  they follow the old "snapshot before each system update" choice.
- Reminders already set still ring in guest mode: they are the owner's.
- The phone link ports are shared by all accounts of the computer: one
  account turning the link off closes them for everyone.
- The family web filter does not work when systemd-resolved is in use (the
  dialog warns).
- `steam-devices` is no longer in the image: it is installed with Steam.
- The Fortress and Watch wallpapers are gone (18 wallpapers remain); a
  desktop that used one of them gets the black pyramid.
- The `zeta-emoji` command is removed (the emoji picker is `Super + .`).
- The copies of the developer documents in `/usr/share/zeta/docs` are no
  longer shipped; the documents are in the project repository.
- News feeds: only the feeds chosen in Settings › AI › Today's Facts are
  read, and BBC News is off by default.

## Known limits

- The on-screen keyboard has no Italian layout (accented letters through
  its Cmp key).
- ZETA cannot wake a suspended computer for an alarm.
- Looking at the screen is slow without a graphics card: on a 4-core
  processor the first word comes after about 20 seconds.
- .NET Windows programs do not run (Wine's extra parts are not downloaded).
- Talking over ZETA while she speaks needs audio with short buffers. In
  virtual machines (long buffers) the conversation takes turns instead: wait
  for the end of her answer, or press `Esc`.
- On a Mac, the VirtualBox machine stops when ZETA starts listening if
  macOS has not been told yet whether VirtualBox may use the microphone:
  answer Allow (System Settings › Privacy & Security › Microphone), or turn
  off "Enable Audio Input" in the machine's audio settings if you do not use
  the voice.
- On a Mac with Apple Silicon, VirtualBox can stop on the logo now and then
  during a restart (about 1 time in 8 in our tests; VMware Fusion: 0 in 11).
  Choose Machine › Reset: the next start is normal and nothing is lost.
