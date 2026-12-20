# Updating ZETA RAYS without reinstalling

Two ways, for two moments:

| | A. Upgrade file | B. Software Update (APT repository) |
|---|---|---|
| For | 4.5, 5.0 or 5.1 moving to the current release (6.0; 4.5 only for 5.0 and 5.1; 3.5 to 4.0 and earlier before) | ZETA RAYS 3.0 and later, for every update after it (5.0 and 5.1 to 6.0) |
| What the user does | runs one file, once | nothing special: Settings › Software Update |
| Built by | `tools/make-upgrade.sh` | `tools/make-zeta-debs.py` + `tools/make-apt-repo.py` |
| Published at | next to the images (`download.zetarays.org/releases/VERSION/`) | `https://zetarays.org/apt/` |
| AI engine (Ollama) | updated to the release's version (6.0: 0.40.24) | stays as it is (a 5.x computer keeps 0.40.21) |
| Restore point first | yes, from 4.5 on (the file fixes the old helper first) | from 6.0 on; the 5.x to 6.0 step itself gets none (the 5.x helper runs before the package arrives and Timeshift refuses its `--tags O`) |

Debian packages keep updating from the Debian servers on every version, as
before; both paths are about the ZETA RAYS components themselves.

---

## A. The upgrade file (4.5, 5.0 and 5.1 to 6.0; 4.5 to 5.0 and 5.1, 3.5 to 4.0, 3.0 to 3.5 and 2.5 to 3.0 before)

**6.0.** The file starts from 4.5 and also upgrades 5.0 and 5.1 computers:
`ZETA_UPGRADE_FROM` keeps its default (`FROM="${ZETA_UPGRADE_FROM:-4.5}"` in
`tools/make-upgrade.sh`), the bundle compares `.cache/src-4.5-release-config`
with the 6.0 tree (new packages, services, Hyprland), and `ALSO_FROM` in
`tools/make-upgrade.sh` passes the released 5.0 and 5.1 configurations
(`--also-from 5.0=.cache/published-5.0-config`,
`--also-from 5.1=.cache/v60/src-5.1/live-build/config`, read-only; the 5.1
copy matches the manifest of the delivered 5.1 `.run` file by file). With
them the manifest records, for every `/etc` file, the copy each release
shipped (`shipped`), so a computer is judged by its own release: a file the
release did not change against it stays as the owner has it, one its owner
deleted stays deleted, one its owner changed gets a `.dpkg-dist`. Files only
5.0 or 5.1 shipped and 6.0 dropped (`cap_answers.py`, the six solid
wallpapers) are removed from the computers that have them. The packages a
release listed and 6.0 no longer does (`retired`, 5.1: `switcheroo-control`)
are removed when nothing else needs them. `tools/apt/known-etc.json` adds
the `/etc` copies installed images had. The title bars plugin and
`zeta-pointer` built by the 6.0 image travel as ready files
(`--hyprbars-so`, `--pointer-bin`, both required): 5.0 and 5.1 already have
the 6.0 Hyprland (+zeta3), so nothing would rebuild their plugin. On a 5.0 or
later computer the upgrade first asks the restore point helper for a restore
point (the same rules as before any apt change) and leaves the Settings ›
Backup switch as it is. The names are `zetarays-6.0-upgrade-amd64.run` and
`-arm64.run`; path B (Settings › Software Update) still brings 6.0 to 5.0 and
5.1 too. The users' settings move at the next login through every migration
file newer than their release, in order (`update-5.0-*`, `update-5.1-*`, then
`update-6.0-0-defaults.json`, `update-6.0-nvidia.json`,
`update-6.0-snap-drag.json`, `update-6.0-z-shortcuts.json`);
`update-6.0-0-defaults.json` is generated with
`gen_migration.py 6.0 --from 5.1 --config .cache/v60/src-5.1/live-build/config
--also-config 5.0=.cache/published-5.0-config --also-config
5.0=.cache/v50plus/src-5.0-delivered/live-build/config`, so the untouched
files of 5.0 users are replaced too. The VM procedure is in
`.cache/v60/vm/upgrade-test.md` (build computer only).

**5.0.** `tools/make-upgrade.sh` builds from the released 4.5 configuration
(`.cache/src-4.5-release-config`, a copy of the untouched 4.5 tree). Everything
below holds; what 5.0 adds:

- **Kitten voices** (`--kitten cache/kitten`): the model, vocabulary and voice
  packs travel as ordinary ZETA RAYS files (checked against
  `tools/download-kitten.sh`), so they are backed up and rolled back like the
  others. The voice in use does not change: Settings › AI › Voice lists them.
  The vision model is only named in the summary (Settings › AI offers it).
- **The person's own settings** (`ALWAYS_KEEP`): ufw user rules,
  `/etc/nftables.d`, `/etc/ssh`, `/etc/zeta/protected-paths` and
  `/etc/zeta/upgrade-keep` are treated as if `upgrade-keep` listed them: never
  replaced or removed, a new version only goes next to them (`.dpkg-dist`).
  They, the ufw base rules and the `/etc` entries of `PROTECTED_SYSTEM` are
  compared before and after (`settings_record` / `settings_compare`).
- **Firewall file**: an `/etc/nftables.conf` changed on the computer stays; the
  upgrade says that the phone link and the hotspot need the sets of the new
  version (`.dpkg-dist`).
- **Restore points** (`restore_points_step`): on after the upgrade only when
  someone had the 4.5 «snapshot before each update» switch on.
- **User settings** (`update-5.0-0-defaults.json`, `gen_migration.py 5.0
  --from 4.5`; `update-5.0-waybar.json`): the new step `append` adds the
  `#privacy` rules to a Waybar `style.css` the user changed; a shortcut that
  called `zeta-emoji` (removed) calls `zeta-panel emoji`.
- Tests: `tools/tests/test_upgrade_bundle.py` (the bundle against the tree:
  files, hooks, units, texts, removals, migrations) and
  `tools/tests/test_upgrade_run.py` (the whole .run in test roots: upgrade,
  second run, rollback, dry run, failure, user migration).

**4.0.** `tools/make-upgrade.sh` builds from the released 3.5 configuration
(`.cache/src-3.5-release-config`, read-only; `ZETA_UPGRADE_FROM` builds from
another one). Everything below about 3.0 → 3.5 holds for 3.5 → 4.0. What
4.0 adds to the steps:

- **/etc/fstab checks before anything changes** (`fstab_problems`): the
  upgrade stops if two lines mount the same folder, or if a data disk listed
  in fstab is connected (its UUID, LABEL or device is present) but not
  mounted: in that state anything written under the mount point would land
  on the system disk and fill it. A data disk that is not connected (a NAS
  that is off) is only noted. Network shares, `noauto` lines and system
  mount points are never a problem.
- **Data disks recorded on their own** (`auto_protected_paths`): every data
  disk mounted from fstab is recorded and checked like the folders of
  `/etc/zeta/protected-paths`, with a light record (names, sizes, dates, no
  fingerprint) and a limit of 300,000 items; past it the disk is noted as
  too large to record and the upgrade goes on.
- **System files never written** (`PROTECTED_SYSTEM`): fstab, crypttab,
  exports, Samba, autofs, NFS, `.mount`/`.automount` units, and the
  folders, units and overrides of Jellyfin, Plex and Emby.
- **Media servers** (`media_hold`): their packages are held with `apt-mark`
  while apt runs (the previous hold state is restored afterwards); the state
  of their services is read before and after, and a server that was running
  and is not any more is reported with the command to start it.
- **SSH from the internet** (`ssh_internet_step`): `/etc/pam.d/sshd` is saved
  for `rollback.sh` and gets `@include zeta-ssh-internet` before
  `common-auth` (passwords of 8 characters or more from non-local addresses).
  The SSH choice of the computer is not changed.
- **New home folders private** (`home_mode_step`): `HOME_MODE 0700` in
  `/etc/login.defs` and `DIR_MODE=0700` in `/etc/adduser.conf`, both saved
  for `rollback.sh` first. Existing home folders are not changed.
- **AI service**: the new `ollama.service` (sandboxed) and the `zeta-ai-tier`
  generator; `daemon-reload` runs the generator, then the service restarts.
- **User settings** (`update-4.0-0-defaults.json`, generated by
  `tools/upgrade/gen_migration.py 4.0 --from 3.5`): settings files the user
  never changed are replaced, new shortcuts are added to a changed
  `hyprland.lua`. A changed `hyprland.lua` keeps its own window rules: the
  4.0 window sizes and per-monitor scale need the new file (copy
  `/etc/skel/.config/hypr/hyprland.lua` over it after saving your own).
- Tests: `tools/tests/test_upgrade_guard.py`.


**3.5.** `tools/make-upgrade.sh` builds from the released 3.0 configuration
(`.cache/src-3.0-release-config`, read-only; `ZETA_UPGRADE_FROM=2.5` builds
from 2.5 instead). Everything below about 2.5 → 3.0 holds for 3.0 → 3.5.
What 3.5 adds to the steps:

- **Protected data.** The upgrade never writes under `/home`, `/root`,
  `/srv`, `/mnt`, `/media` or `/run/media`: the bundle builder refuses a
  bundle with a file there, the upgrade stops before changing anything if
  its plan has one, and `rollback.sh` skips such paths. The folders listed in
  `/etc/zeta/protected-paths` on the computer (one absolute path per line;
  none are listed by default, so private paths never go into a public file)
  are recorded before the upgrade: names, sizes, dates, permissions, owners
  and a fingerprint of the first and last 64 KB of every file, plus whether
  the folder is on a network filesystem and where it is mounted. They are
  compared after the upgrade (and after a rollback); a difference is printed
  in capitals and saved in the state file. A folder that is listed but not
  there (a NAS that is off) is noted and the upgrade goes on; a folder that
  is there but cannot be read completely stops the upgrade before anything
  changes (NFS with root squashing, a failing disk): unmount it, or fix the
  access, and run the upgrade again. `sudo zeta-upgrade-verify` compares
  the folders with the record later, for example once the NAS is back.
- **Security steps** (`security_steps`): the ZETA WATCH audit rules are
  loaded (`augenrules --load`), a new `/etc/nftables.conf` is checked with
  `nft -c` but the firewall is **not reloaded** while the computer runs (the
  file starts with `flush ruleset`, which would also wipe rules that Docker,
  a media server or a VPN added, and a restart would turn on a firewall the
  user turned off): the new rules apply at the restart the upgrade asks for.
  rkhunter follows package updates (`APT_AUTOGEN`) and gets the reference
  of this system's files.
- **Settings files to keep.** `/etc/zeta/upgrade-keep` on the computer (one
  path or folder under `/etc` per line, `#` for comments, empty by default)
  lists system settings the upgrade must leave as they are: the new version
  is only saved next to them as `.dpkg-dist`, and the dry run lists them.
  Settings files the user already changed are kept anyway, as dpkg does.
  `zeta-watch.service` and `zeta-watch-scan.timer` are enabled by the
  `systemctl enable` lines new in hook 0100.
- SSH keeps the choice of the computer (off, local network or internet);
  the port stays 22.

Before upgrading a computer with data you cannot lose: list its data
folders in `/etc/zeta/protected-paths` (and in `/etc/zeta/upgrade-keep`
any system setting it depends on), run the upgrade with `--dry-run`
first (it prints what it recorded), and test the same upgrade on a copy or
a snapshot of the system.


### Building it

```
tools/make-upgrade.sh            # both architectures
tools/make-upgrade.sh arm64      # one
```

Output: `out/zetarays-3.0-upgrade-amd64.run` and `-arm64.run` (about 25-35 MB
each), each with a `.sha256` file. One file per architecture because of the
AI engine; everything else is the same.

It runs the same generation steps as `build.sh` (translations, assets,
Firefox start page, boot theme), then `tools/upgrade/make_bundle.py`, which
compares the released 2.5 configuration (`.cache/src-2.5-release-config`,
read-only) with the current tree and packs:

- the ZETA RAYS files of `includes.chroot` (the list and the rules are in
  `tools/upgrade/zeta_files.py`): everything under `/usr` that ZETA RAYS
  ships, `/etc/skel`, and the ZETA RAYS files in `/etc`. Left out: AI models,
  files of the live session (`live-config`), the installer (Calamares
  removes itself from installed systems), inputs of the build hooks;
- `ollama.service` as hook 0300 writes it, and the extra package sources of
  `config/archives`;
- the list of packages added to `config/package-lists` since 2.5 (computed
  per architecture, `#if ARCHITECTURES` blocks included) and the
  `systemctl enable/disable` lines added to the hooks since 2.5;
- the Ollama runtime from `cache/ollama-linux-ARCH.tar.zst`, without the GPU
  libraries (hook 0300 removes them from the image too): about 60-120 MB
  unpacked instead of 2 GB;
- the build hooks that the upgrade runs again (`0500` menu, `0600` legal
  documents, `0650` security scans);
- the patched Hyprland packages and hooks 0350/0400 only if the patched
  Hyprland differs from the one 2.5 installed (today it does not);
- `zeta-rays-release` (path B's package source), if the repository key exists;
- SHA-256 checksums: of the whole payload (checked before anything else) and
  of each file in it.

**Reviewed hooks.** If a build hook changed since it was last reviewed for
the upgrade, `make-upgrade.sh` stops and names it. Read the change and
decide whether the upgrade has to repeat it on an installed system (see the
`how` notes in `tools/upgrade/hooks-reviewed.json`; the code is
`tools/upgrade/zeta_upgrade.py`, function `post_steps`), then run
`tools/make-upgrade.sh --accept-hooks`. This keeps a change made only in a
hook (a new service, a new generated file) from silently missing from the
upgrade.

**User settings.** The changes to `/etc/skel` reach existing users through
`zeta-migrate-user` at their next login: `usr/share/zeta/migration/update-3.0-0-defaults.json`
(generated by `tools/upgrade/gen_migration.py 3.0`) replaces the default
files a user never changed, keeps the changed ones (the new version goes to
`~/.local/state/zeta/migration-new/` for comparison), adds the new files
and, in a changed `hyprland.lua`, appends the new shortcuts in a marked
block (only single-line `hl.bind(...)` lines that use nothing but the `hl`
API and `mod`, each in `pcall`, never a key the user already bound). Other
`update-3.0-*.json` files sort after it and patch only what a user changed.

### Publishing it

Upload both `.run` files and their `.sha256` next to the 3.0 images, in
`download.zetarays.org/releases/3.0/ARCH/upgrade/`. The download section of
the website links them ("Already on 2.5? Upgrade without reinstalling",
`#upgrade`); `tools/sync-site.sh` copies them from `out/` into the delivery
folder if they are not there yet and writes their sizes and checksums into
the page and into `SHA256SUMS`.

### What the user does

From a terminal (recommended):

```
sudo bash zetarays-3.0-upgrade-amd64.run --dry-run   # shows what would change, changes nothing
sudo bash zetarays-3.0-upgrade-amd64.run             # upgrades (asks before starting)
```

From the file manager: right-click the file › Properties › Permissions ›
allow running it as a program, then double-click it and choose Run. A
terminal window opens, the system asks for the administrator password, and
the progress is shown there. At the end it offers to restart.

Messages are in Italian when the session language is Italian, English
otherwise (the table is `tools/upgrade/data/it.json`, built into the file:
the 2.5 translations do not have these texts. Do not merge it into
`po/it.po`: `tools/i18n.py check` would report the strings as stale).

### What it does on the computer

1. **Checks**, nothing changed if one fails: ZETA RAYS 2.5 (`ID=zeta`,
   `VERSION_ID` in `/etc/os-release`; 3.0 is accepted too, see re-runs),
   the architecture, not the live session, free space, the Debian servers
   reachable, no other package manager running.
2. **Backup** in `/var/backups/zeta-rays-2.5-DATE/`: a copy of every file
   that will be replaced or removed (`files/`, listed in `replaced.txt`),
   the list of files that did not exist (`created.txt`), the old Ollama
   runtime, the package list before, and `rollback.sh`.
3. **Packages**: `apt-get update`, the packages new in 3.0
   (`--no-install-recommends`, as the image), then the pending Debian
   updates (`dist-upgrade`). If apt would remove any package, it stops
   first. Hyprland must stay the patched `+zeta` build.
4. **ZETA RAYS files**: `/usr` files replaced; `/etc` files replaced only if
   they are exactly the 2.5 version (or missing because they are new). A
   file changed on the computer (for example the automatic security updates
   switch) stays, and if 3.0 changed it the new version is written next to
   it as `FILE.dpkg-dist` and listed at the end. sudoers and firewall files
   are checked (`visudo`, `nft -c`) before they are installed. Then the
   Ollama runtime (the service is stopped and started again), the version
   (`/etc/os-release`, `/usr/lib/os-release`, `/etc/issue`, `/etc/issue.net`,
   `/etc/motd`; the GRUB theme carries it in the bundle) and the new
   services. If anything in this step fails, the files are put back at once
   (packages installed by apt stay: they work with both versions).
5. **What the hooks do**: `daemon-reload`, schemas, icon caches, menu
   database, precompiled Python, hooks 0500/0600/0650, new locales if
   `languages.json` changed (the user's language is never reset), boot
   splash and initramfs if the boot theme changed, `update-grub` if
   `/etc/default/grub.d` changed, `zeta-rays-release`.
6. **Summary**, log in `/var/log/zeta-rays-upgrade.log`, restart.

The AI model is not in the file (2.5 GB). The model the computer has keeps
working; Settings › AI shows "Recommended for this computer" with the 3.0
model and downloads it with one click.

Not upgraded by the file: the voices and speech models (same as 2.5),
LocalSend (same version). New firewall rules apply after the restart (the
running firewall is not reloaded during the upgrade).

**Running it again** is safe: unchanged files are skipped. If it was
interrupted (window closed, power cut), the next run resumes with the same
backup, so the copies of the 2.5 files are never overwritten.

**Going back**: `sudo bash /var/backups/zeta-rays-2.5-DATE/rollback.sh`, then
restart. It restores the files and the old Ollama runtime and undoes the new
services; packages stay. User settings changed at login have their own
copies in `~/.local/state/zeta/migration-backup/`.

### Testing it in a 2.5 virtual machine

1. Take a snapshot of the 2.5 VM. Copy the file into it (for example
   `scp out/zetarays-3.0-upgrade-arm64.run zeta@VM:`).
2. `sudo bash zetarays-3.0-upgrade-arm64.run --dry-run`: check the lists
   (new files, `.dpkg-dist` candidates, new packages, Ollama).
3. `sudo bash zetarays-3.0-upgrade-arm64.run`, answer `y`.
4. Check: `cat /etc/os-release`, `tail -50 /var/log/zeta-rays-upgrade.log`,
   `ls /var/backups/`, `ollama --version`, `systemctl status ollama`,
   `apt-cache policy zeta-rays-release`.
5. Restart, log in, then `cat ~/.local/state/zeta/migrated-update-3.0-0-defaults`
   and `zeta-selftest system` (`zeta_updates_source`,
   `upgrade_record_consistent`, `user_migrations_valid`, `no_failed_units`).
6. Run the file again: "0 new, 0 changed".
7. `sudo bash /var/backups/zeta-rays-2.5-*/rollback.sh`, restart: 2.5 again.
8. From the file manager: double-click (after allowing it to run): the
   terminal window and the password dialog must appear.

The upgrade logic can also be tried without a VM, on a copy of a system
tree: `bash FILE.run --root=/some/dir --dry-run` (no root needed; apt and
system commands are only printed).

---

## B. Updates through Software Update (APT repository)

### How it fits together

- **`zeta-rays-release`** (built by `tools/make-zeta-debs.py --release-only`):
  the source `/usr/share/zeta-rays-release/zeta-rays.sources` (deb822,
  `https://zetarays.org/apt/`, suite `trixie`, component `main`, `Signed-By`
  the key below), `/usr/share/keyrings/zeta-rays-archive-keyring.gpg`, and
  `/usr/share/zeta-rays-release/check-source`, run by APT before every update
  (`/etc/apt/apt.conf.d/50zeta-rays-source`) and by the package's postinst.
  The check copies the source to `/etc/apt/sources.list.d/zeta-rays.sources`
  only while `https://zetarays.org/apt/dists/trixie/InRelease` answers and
  removes it otherwise: a repository that is not published yet (or a site
  that is down) never makes `apt update` and Software Update fail. APT reads
  its sources before the check runs, so a change applies from the next update.
  The 3.0 image installs the package (hook 9993, after the final package
  upgrade, so the image build never reads that source), and so does the 2.5
  upgrade file. `zeta-apt-sources` (installer step) runs the check too.
- **`zeta-rays-desktop`** (built by `tools/make-zeta-debs.py`): the same
  files as the image (`tools/upgrade/zeta_files.py`, the same list the
  upgrade file uses). Files outside `/etc` that are ZETA's own belong to the
  package. Every `/etc` file (and the few files a Debian package may also
  ship) is stored in `/usr/share/zeta-rays-desktop/` and copied by
  `postinst`: `/etc/skel` is replaced, any other `/etc` file only when it is
  still exactly as a release shipped it (otherwise the new version goes next
  to it as `.dpkg-dist`). There are no dpkg conffiles: the first time the
  package arrives on an installed system every `/etc` file is already there,
  and dpkg would stop to ask about each one the owner changed.
  `/etc` files unchanged since the last release are not shipped at all: the
  image build completes some of them (the ufw rules,
  `52zeta-security-updates`), so writing the source copy back would undo
  that.
  `postinst` also raises the system version to the package's (a 5.0
  computer becomes 5.1: os-release, `/etc/issue`, `/etc/issue.net`, the
  motd, `/usr/share/zeta/version`), only upwards, as the `.run` upgrades
  did. It also rebuilds schemas, icon caches, the menu database and the
  precompiled Python, reloads systemd and udev.
  **From 6.0** it is built per architecture (`zeta-rays-desktop_V_ARCH.deb`)
  and decides like the upgrade file, with its engine: `make_bundle.compute`
  against `make_bundle.RELEASED_CONFIGS` (5.0, 5.1); it ships
  `/usr/share/zeta-rays-desktop/{zeta_upgrade.py,deb_apply.py,manifest.json,files.tar.gz}`
  and `postinst` runs `deb_apply.py configure` (`/etc` judged by the
  computer's own release, 5.x-only files removed, retired packages removed
  after apt by the one-off unit `zeta-rays-retire`). `Depends`: python3, the
  packages new since 5.0 or 5.1, `hyprland (>= ...+zeta3)`: 4.5 (+zeta2)
  keeps it back and `preinst` refuses releases before 5.0. The title bars
  plugin and `zeta-pointer` come from `out/` (`--built`; missing = no
  build); `tools/build-all.sh` makes the packages in `out/debs-VERSION`
  and copies them to the delivery folder. The desktop package is
  `Protected: yes`: it arrives as an automatic dependency, and without that
  removing `zeta-rays-release` would let `apt autoremove` delete every
  ZETA RAYS file.
- **From 5.1 the release package pulls in the desktop package**
  (`make-zeta-debs.py --desktop-dep`: `Depends: zeta-rays-desktop (>= V)`,
  version `V~update`: the image and the upgrade file install `V` without the
  dependency, a different package that must not share its version, and
  `V~update` sorts below `V`, so a computer with the image's `V` keeps it).
  5.0 images install only `zeta-rays-release`, and Software Update shows
  updates only for installed packages: the 5.1 release package appears in
  Software Update and brings the desktop package, which from then on updates
  like any other package. dpkg overwrites the files `includes.chroot` put
  there (they belong to no package). Checked on an untouched 5.0 VM:
  `dpkg-deb -c FILE | awk '{print $6}' | sed 's#^\./#/#' | xargs -r dpkg -S`
  lists no file of another package, no question is asked, the ufw rules stay.
  Settings in the users' homes change through `zeta-migrate-user` at the next
  login (a new `usr/share/zeta/migration/update-5.0-N-*.json`).
- **5.0 and 5.1 to 6.0.** The same path: build the 6.0 packages with
  `python3 tools/make-zeta-debs.py --desktop-dep` (so that a 5.0 computer,
  which has only `zeta-rays-release`, also gets `zeta-rays-desktop`), publish
  them with `tools/make-apt-repo.py --keep-old`, and Settings › Software
  Update shows them. From a terminal: `sudo pkcon refresh && sudo pkcon
  update` (or `sudo apt update && sudo apt upgrade`). `postinst` raises the
  version to 6.0 (os-release `VERSION`, `/etc/issue`, the motd,
  `/usr/share/zeta/version`); `VERSION_CODENAME` stays `trixie`, the Debian
  release, and the name "Obsidian" appears only in the release notes and on
  the website. The users' settings move at the next login through the
  `update-6.0-*.json` files. The VM test is in
  `.cache/v60/vm/upgrade-test.md` (section 7, build computer only).
- Software Update (PackageKit) needs no change: it lists updates from every
  configured source.

### The signing key

```
tools/apt/gen-repo-key.py          # once; prints the fingerprint
```

- Private key: `~/RAiX/.cache/v30/repo-key/private-ed25519.pem` (folder 0700,
  file 0600). It never goes into the repository, the images or the website.
  **Back it up offline** (two copies): every system that trusts this key can
  only be updated with a signature made by it.
- Public key: `tools/apt/zeta-rays-archive-keyring.gpg` (what apt reads) and
  `.asc` (for people), committed with the sources.
- Format: OpenPGP v4, Ed25519, SHA-512 signatures, written by
  `tools/apt/openpgp.py` (no GnuPG needed on the Mac). Checked by an
  independent parser; to be confirmed once with GnuPG/Sequoia in a VM:
  `gpgv --keyring ./zeta-rays-archive-keyring.gpg InRelease` and
  `sqv --keyring ./zeta-rays-archive-keyring.gpg InRelease`.

### Publishing a release of the packages

```
python3 tools/make-zeta-debs.py --desktop-dep        # out/debs-VERSION: zeta-rays-release_VERSION~update_all.deb, zeta-rays-desktop_VERSION_{amd64,arm64}.deb
python3 tools/make-apt-repo.py --keep-old SITE_COPY  # out/apt/, signed
```

`--keep-old` points to a copy of what is online, so older versions stay in
the pool. Upload `out/apt/` to `https://zetarays.org/apt/` as static files
(any web server; HTTPS; `.deb` as `application/vnd.debian.binary-package`
or `application/octet-stream`; `InRelease`, `Release`, `Packages` as plain
files). Upload the pool first and `dists/` last, so a client never sees an
index that names a file not yet there.

**Release blocker**: publish the repository (at least the 3.0 packages)
before the 3.0 images and the upgrade file go out. Until
`https://zetarays.org/apt/dists/trixie/InRelease` exists, every
`apt-get update` on 3.0 reports an error for that source (Debian updates
still install) and Software Update shows a warning. `make-ova.sh` already
tolerates it while building.

### Checking a published repository from a ZETA RAYS 3.0 VM

```
sudo apt-get update                      # no error for zetarays.org
apt-cache policy zeta-rays-release       # candidate from https://zetarays.org/apt trixie/main
pkcon get-updates                        # a newer zeta-rays-* appears here and in Settings › Software Update
```

---

## C. Reinstalling keeping your files (6.0)

For a system that no longer starts or is broken beyond a restore point. The
rules are in `usr/lib/zeta/system/reinstall.py` (its docstring lists what is
replaced and what is kept); the tool is `zeta-reinstall` (root, live system
only); tests: `tools/tests/test_reinstall.py`.

- **From the USB stick**: the boot menu entry «Repair an installed ZETA RAYS»
  (kernel word `zeta-repair`) runs `zeta-repair-console.service`, which opens
  the tool on its own console before the desktop (it works without 3D):
  reinstall keeping the files, go back to a restore point
  (`restore_points.restore_onto`), repair the boot loader (`zeta-repair-boot`),
  or simulate. On the live desktop, Settings › Recovery opens the same tool.
- **What it does**: rsync of the USB stick's squashfs over the installed root,
  `--delete` for `/usr`, `/etc`, `/boot`, `/opt`, the top-level links and the
  package database; `/var` only gets the files it lacks; everything else at
  the top level is untouched. Kept: `/etc/zeta/protected-paths`,
  `/etc/zeta/upgrade-keep` (its `/etc` lines), `PROTECTED_SYSTEM` (same list as
  the upgrade file), every fstab mount point, and the identity of the computer
  in `/etc` (`KEEP_ETC`). Accounts are merged (people, passwords, groups, the
  system accounts added later; numbers that change are followed by the kept
  files). Services turned on by hand come back. Then, inside the system: the
  live-only packages are purged (only if apt would remove nothing else),
  `locale-gen`, `zeta-apt-sources`, `update-initramfs -u -k all`, and
  `zeta-repair-boot --mounted`. A copy of the old `/etc` and the list of
  programs to install again go to `/var/lib/zeta/recovery/`.
- **Safety**: dry run first (`rsync --dry-run`, the list in
  `/run/zeta-reinstall/dry-run.txt`), the plan, then the computer's name typed
  as confirmation. Refused: another OS, a newer release, another architecture,
  a hibernated system, ext4 errors, `/usr` `/var` `/etc` `/opt` on their own
  partitions, an encrypted or LVM system the USB stick cannot open at start,
  a protected path that holds system files, a person's account number taken by
  the release, anything mounted inside the system during the copy, too little
  space. A rule self-check (`reinstall.fate`) proves every kept path is
  excluded before rsync runs. Interrupted? Run it again: it finishes.
- **From the internet**: Settings › System › Recovery checks
  `https://download.zetarays.org/releases/VERSION/SHA256SUMS`, its signature
  `SHA256SUMS.gpg` (gpgv against `/usr/share/keyrings/zeta-rays-archive-keyring.gpg`,
  the key of the APT source: unsigned or badly signed, nothing is downloaded;
  every redirect must stay on https) and the image
  size; `/usr/libexec/zeta-reinstall-image prepare` (pkexec) downloads the lite
  image (full with «Include the AI models») to `/var/lib/zeta/recovery`,
  verifies SHA-256, writes the GRUB entry (`/etc/grub.d/42_zeta_reinstall`
  prints `/var/lib/zeta/recovery/grub-entry.cfg`: loopback + `findiso=` +
  `zeta-reinstall`), `update-grub`, `grub-reboot zeta-reinstall`. The image
  boots straight into the reinstall of the system that holds it, which removes
  the image afterwards. Not offered when GRUB cannot read the disk (encrypted).
  **Release step**: publish `SHA256SUMS` and `SHA256SUMS.gpg` (with the lite
  images) in `releases/VERSION/`, next to the `amd64/iso/` and `arm64/iso/`
  folders; `tools/sync-site.sh` signs it (`tools/apt/sign-sums.py`, the
  repository key read in place, never copied).
