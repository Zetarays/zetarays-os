# ZETA RAYS OS: what leaves your computer

This document states plainly which data leaves your computer when you use
ZETA RAYS OS, where it goes and how to stop it.

*(Versione italiana: `PRIVACY.it.md`, in this same folder.)*

## The rule

**ZETA RAYS collects nothing.** There is no telemetry and no ZETA RAYS server
that the system sends statistics, error reports or usage habits to. The
system has no account and never asks you to sign up.

Anything that leaves the computer does so only to do something you asked
for, and the complete list is below.

## 1. System updates

**Where**: `deb.debian.org`, `security.debian.org` and their mirrors.
**When**: when you check for updates or install apps (Settings › Software
Update, Synaptic, or `apt`). On an installed system, also once a day for the
automatic security updates (on by default after installation), and once a
week if you turn on the update reminder. Never in the live session unless
you ask.
**What**: which packages you request. Your IP address is visible to the
server, as with any download.
**ZETA RAYS updates** come from `zetarays.org/apt` in the same way, at the
same moments: before each package check the system asks that address
whether the ZETA RAYS repository is there (one small request, nothing about
you or the computer is sent), and uses it only if it answers.
**Can it be avoided**: yes. Turn off "Install security updates
automatically" in Settings › Software Update, and do not update. This is not
recommended: updates bring security fixes.

## 2. The ZETA assistant

**ZETA uses only AI models that run on your computer.** Since ZETA RAYS 2.5
there are no online AI services in the system: no remote model of any
company, no API keys, and no fallback to the
cloud when the local model is busy or short of memory (ZETA then uses a
smaller local model, or tells you). Questions, answers, the conversation,
the things you ask ZETA to remember, your voice and your files never leave
the computer. It works offline.

The model runs in Ollama, which listens only on `127.0.0.1` (this computer)
and has its own cloud features switched off (`OLLAMA_NO_CLOUD=1`): Ollama's
"cloud" models, which would run on ollama.com, cannot be used, and ZETA
refuses them.

Since 4.5 the model is run by ZETA CORE, for your user only, on a private
channel of this computer (a file only your account can open, with no network
port); Ollama answers when ZETA CORE can't start. To answer faster after a
pause, ZETA CORE keeps on disk the start of the conversation it has already
read: only ZETA's own instructions, never your questions or answers, in a
folder only your account can open (`~/.cache/zeta/engine`). Colibri, the
experimental engine for large models, listens only on `127.0.0.1` with a key
that only your account can read, and ZETA sends it nothing unless the port
belongs to your own account.

**Downloading another model (only if you ask).** *Settings › AI › Download a
model* fetches the model files from `registry.ollama.ai` (the Ollama
library). Only the name of the model is sent, as with any download. The
models included in the image need no download.

The optional models offered in *Settings › AI* (for example the one that
lets ZETA look at the screen or at a picture) come from the same library in
the same way, only when you click Download. Once downloaded they also run on
the computer: the pictures they look at never leave it.

**Looking up current information (on by default).** A model only knows
the world up to its training date. For questions about current facts (who
holds an office, news, prices, versions, weather, results) ZETA looks up
public sources first, so that the answer is current. Only those questions
do: everything else stays on the computer. You can turn it off with the
switch in *Settings › AI › Current Information*: then nothing below is
sent, weather, news and web pages included.

| What | Where it goes |
|---|---|
| Your question, shortened to its key words | `it.wikipedia.org` or `en.wikipedia.org` (search and page extract) |
| The same, only if you also turn it on | `api.duckduckgo.com` (instant answers) |
| A question about Linux or a command, shortened to its key words | `wiki.archlinux.org` (the ArchWiki; the command's manual page is read on the computer) |
| The name of a town and the language of your question | `geocoding-api.open-meteo.com` |
| The position of that town, rounded to two decimals | `api.open-meteo.com` |
| Nothing but the request itself | the address of each news feed you turned on |
| Nothing but the request itself | the page whose address you gave |

**Weather.** When you ask about the weather, ZETA sends the name of the
town you said and the language of your question to Open-Meteo to find
where it is, and then the position of that town, rounded to about one
kilometer, to get the forecast. The town is the one you name: ZETA never
works out where you are from your connection. It is saved on your
computer (`~/.config/zeta/place.json`) and you can change or delete it in
*Settings › AI › Today's Facts*.

**News.** When you ask for the news, ZETA downloads the feeds you turned
on in *Settings › AI › Today's Facts*, the way a feed reader does. Each
publisher sees one request for its feed and nothing about you.

**Web pages.** When you give ZETA the address of a page to read or
summarize, or ask for more about one of the headlines, it downloads that
one page. The site sees one request for that page. ZETA never opens an
address you did not give, and never an address on your own network unless
you typed it. The text of the page is read by the model on your computer
and is not kept.

Only the question is sent: never the conversation, never your files, never
anything else. No cookies are kept, the requests identify themselves as
ZETA RAYS (User-Agent), and they stop after 5 seconds (8 seconds for a web
page). The sources used are shown under the answer with their address and
date. With the switch off, or without a network, ZETA says that current
facts can't be verified.

**Emails.** When you ask ZETA to write an email, the local model writes a
draft and ZETA opens it in your mail program. ZETA never sends anything:
you read the draft and send it yourself. The address of the person you
name is looked up in the mail program's address book, on the computer.

What ZETA remembers is kept in one file, `~/.local/share/zeta/memory.db`,
readable by you only (permissions 600, folder 700): the latest conversation
(kept for 30 days unless you choose otherwise), the long-term memories you
asked for, and the web sources of earlier answers. *Settings › AI › Memory*
lists them, exports them and deletes them; `zeta --forget-all` deletes them
from the terminal. Nothing is remembered for the long term unless you ask.

**Guest mode** (*Settings › Privacy*, or the Control Center) is for when
someone else uses the computer: ZETA still answers, but does not read or
write your conversation, your memories, your reminders or what she did.

Older versions could store API keys for online services in
`~/.config/zeta/keys/`. ZETA RAYS 2.5 no longer reads them; you can delete
that folder.

## 3. Voice, captions and "Hey ZETA"

Speech recognition happens **on your computer**, with the Vosk engine and
the speech models included in the image: conversations with ZETA,
dictation, and "Hey ZETA" when you turn it on (it is off until then).
Microphone audio never leaves the computer and is not recorded to disk: it
is transcribed and discarded. ZETA's voice is also made on the computer.

**Live captions** turn what the computer plays (a video, a call) into text
on the computer, in the same way: nothing is recorded or saved. When you
turn on translated captions, the sentences go to the local model only.

While a program uses the microphone or the camera, or shares the screen, a
sign appears in the bar; *Settings › Privacy* says which program.

## 4. File search and text recognition

The document index and text recognition in images (OCR) work **locally
only**, with Tesseract. The index is kept in `~/.cache/zeta/` and never
leaves the computer. The same goes for "what's on my screen?" and "Ask ZETA
to Summarize": the picture of the window is read on the computer and deleted
at once, and the text goes only to the local model.

**Clipboard history** (Super+V) keeps the last 100 things you copied in
`~/.cache/cliphist`, readable by you only. What password managers mark as a
password is never saved. The switch in the history panel turns it off and
deletes it; "Clear all" deletes it at any time.

**Screenshots and screen recordings** are saved only where you see them
(Pictures/Screenshots, Videos/Screen recordings).

**Photos.** The Photos app reads your pictures on the computer. If you
download the optional model that sees pictures, Photos can describe them so
that you can find them by what is in them: this happens on the computer,
only while it is locked and on AC power, and the descriptions stay in
`~/.cache/zeta/`.

## 5. System Monitor: network location

This is the only outgoing request that might surprise you, so it is worth
reading.

The Monitor's *Map* page shows where the computer appears to be connected
from. To do so it queries **`ipwho.is`**, an external service, which derives
city, country and provider from your public IP address.

- **What is sent**: your public IP address (implicitly, as with any
  connection) and the public addresses of the computers yours is connected
  to (up to 30), to place them on the map.
- **What is not sent**: no data about the computer, no user name, no
  content.
- **When**: only after you turn the feature on in the Monitor (it is off
  until then, and the choice is remembered in `~/.config/zeta/monitor.json`),
  and only while the Monitor is open.
- **Caching**: the result is kept in `~/.cache/zeta/geo.json` so the request
  is not repeated.
- **How to stop it**: turn it off again in the Monitor. With it off, no
  request is made.

A `ping` to a host you type, also in the Monitor, obviously contacts that
host: that is the point of the command.

## 6. Phone link, hotspot, Windows programs

**Phone link** (*Settings › Phone*, off by default). It uses KDE Connect,
which is installed from the software archive only when you ask. While it is
on, the computer and your phone talk directly on your local network: the
firewall opens its ports to the local network only, and nothing goes
through the internet or through a server of ours. It is turned off again
with the same switch, and then nothing of it runs. On a computer shared by
several accounts the ports are shared too: one account turning it off
closes them for everyone.

**Hotspot** (*Settings › Wi-Fi & Network*). Sharing the connection makes
this computer a small Wi-Fi network for your other devices; their traffic
goes out through your connection, as with any router.

**Windows programs.** Wine is installed from the software archive only when
you ask. Its offer to download extra parts from the internet is turned off.

**"Call my daughter"**: ZETA reads the number from Thunderbird's address book
and, only after you confirm, sends it to your paired phone over the local
network; you press Call on the phone. Nothing is sent anywhere else.

## 7. Parental controls (web filter)

Off unless an administrator turns it on for an account in *Settings ›
Users*. While it is on, the names of the sites that account visits go to
the family DNS service the administrator chose (Cloudflare for Families,
AdGuard DNS Family or CleanBrowsing Family), which blocks adult sites.
Other accounts are not affected. *Settings › Privacy* shows it when it is
on. Screen time is counted on the computer only.

## 8. Web browser

Firefox ESR has its own privacy policy and its own connections to Mozilla
(updates, tracking protection). ZETA RAYS does not change or intercept them:
Mozilla's privacy policy applies.

## 9. Security monitoring (ZETA WATCH)

ZETA WATCH works **on the computer only**. It reads the system's own logs
(logins, administrator actions, new users, firewall, open ports) and writes
what it finds to `/var/log/zeta-watch/`, readable only by administrators.
No event, no address and no log is sent anywhere. Blocking an address
after repeated wrong SSH passwords happens in the local firewall.

Two security tools download only their own data, never anything about you:

- **ClamAV** (antivirus) updates its virus signatures from
  `database.clamav.net`, at most once a day and at low priority, on an
  installed system only.
- **Suricata** (network monitoring) is not installed by default. If you
  turn it on in *Settings › ZETA WATCH*, it is installed from Debian and
  downloads the Emerging Threats Open rules from `rules.emergingthreats.net`.

The rootkit checks (rkhunter, chkrootkit) work offline.

**Restore points** (*Settings › Backup*) are copies of the system files on
the computer's own disk, made with Timeshift before updates. Your personal
folders are not copied, and nothing is sent anywhere.

## Where your data lives on the computer

| What | Where |
|---|---|
| Desktop settings | `~/.config/zeta/` |
| Conversations and memories of ZETA (with the corrections she learned) | `~/.local/share/zeta/memory.db` |
| What ZETA did on the computer (passwords hidden) | `~/.local/share/zeta/actions.log` |
| What ZETA did today, for Undo | `~/.local/share/zeta/journal.jsonl` |
| Reminders, timers, alarms, notes | `~/.local/share/zeta/reminders.db` |
| The apps open last time ("pick up where you left off") | `~/.local/share/zeta/sessions.json` |
| Screen time | `~/.local/share/zeta/screentime/` |
| Your rules («when… do…») and routines | `~/.local/share/zeta/rules.json`, `~/.local/share/zeta/routines.json` |
| "ZETA speaks first": what she already told you today | `~/.local/share/zeta/nudges-state.json` |
| The time of your next alarm (only a number), so the computer wakes up for it | `/var/lib/zeta/wake/` |
| The town for the weather | `~/.config/zeta/place.json` |
| Search index, cache | `~/.cache/zeta/` |
| Clipboard history | `~/.cache/cliphist/` |
| Screenshots and recordings | `~/Pictures/Screenshots/`, `~/Videos/Screen recordings/` |
| Login records | `/var/lib/wtmpdb/` |
| ZETA WATCH events | `/var/log/zeta-watch/` (administrators only) |

They are your files, on your disk. Deleting them deletes the data.

## Live system

When you start from a USB stick or an image without installing, **nothing is
written to the computer's disk**: everything stays in memory and disappears
when you shut down.

---

*Last updated: with ZETA RAYS OS 5.1.*
