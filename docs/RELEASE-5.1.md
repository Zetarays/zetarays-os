# ZETA RAYS OS 5.1: release notes

ZETA RAYS OS 5.1: new images, and for computers with 5.0 an update through
Settings › Software Update (the system then shows version 5.1). Everything
runs on your computer, and nothing new stays running in the background.
The manual, in Italian and English, is a PDF on the download page.

## New things to ask ZETA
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

## Rules, moments and routines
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

## Memory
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

## Better understanding
- Dates written as numbers ("on 3/2 at 9"), "in a month", "at the end of
  the month", "every year on May 5".
- After the weather, "and tomorrow?" or "what about Saturday?".
- A request with several steps is never done halfway: if one step is not
  understood, ZETA does nothing and tells you which one.
- "Undo only the second" in English, a bare "reply" after reading an email,
  and reminders that start with the time now work.
- Two voices no longer talk at the same time.

## Desktop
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

## Getting it

- New images: `zetarays-5.1-amd64.iso` / `.ova` (Intel and AMD) and
  `zetarays-5.1-arm64.iso` / `.ova` (Apple Silicon and ARM), from
  https://zetarays.org/ (Download).
- Already on 5.0: Settings › Software Update installs 5.1.
- On 4.5: the upgrade file `zetarays-5.1-upgrade-ARCH.run`, as described in
  the README.
