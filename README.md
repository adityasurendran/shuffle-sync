# Shuffle Sync

A small local app for filling an **iPod Shuffle (3rd or 4th gen)** with songs you pick
from YouTube Music. Search, queue, hit one button — it downloads with `yt-dlp`,
converts to MP3, tags the files, copies them onto the Shuffle, and rebuilds the
player's song index.

```
search → queue → "Add to iPod" → downloads → MP3 + tags → copy → iTunesSD rebuilt
```

No iTunes, no account, no cloud. It's a local web app: a Python backend and a
single-page UI served on `127.0.0.1`.

---

## Requirements

| Thing | Why |
| --- | --- |
| Python 3.10+ | runs the app |
| [ffmpeg](https://ffmpeg.org/) on your `PATH` | converts the audio to MP3 |
| iPod Shuffle **3rd or 4th gen** | these use the flat `iTunesSD` index this app writes |
| USB cable | obviously |

**Not supported:** 1st/2nd gen Shuffle, iPod classic, nano, mini, touch. Those use
the binary `iTunesDB` database with a checksum; the app detects them and refuses to
touch them rather than corrupting anything.

Also: **don't let iTunes / Apple Music sync the Shuffle.** If it opens when you plug
the iPod in, quit it. iTunes rewrites the index file on sync.

---

## Run it

### Windows

Double-click **`run.bat`**. First launch creates a `.venv`, installs dependencies,
starts the server, and opens <http://127.0.0.1:8765/>.

### macOS / Linux

```bash
./run.sh
```

or manually:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python start.py
```

The port is picked automatically if 8765 is busy; the URL is printed in the console.

---

## Using it

1. **Plug in the Shuffle.** It mounts as a drive named `IPOD` and the header chip
   turns green. If auto-detect misses it, click *Connect an iPod* and paste the path
   (e.g. `E:\`), or point it at any folder that has an `iPod_Control` directory.
2. **Find music.** Search songs, or switch to *Albums* / *Playlists* and open a
   collection. Pasting a YouTube / YouTube Music link works too — a single track, an
   album (`MPREb…`), or a playlist (`…&list=…`).
3. **Queue.** `+` adds one track, *Add all N* adds a whole album. The crate shows an
   estimated size against the free space on the device.
4. **Optional:** give the batch a playlist name. The Shuffle will show it as a real
   playlist (that's how you navigate a screenless player).
5. **Add to iPod.** Progress is live per song: download → convert → write.
6. **Eject** when done, then unplug. (Windows caches USB writes; ejecting avoids a
   half-written file.)

Already-downloaded songs are detected by YouTube id and skipped.

The app re-checks the drive every few seconds, so unplugging and replugging (or
Windows changing the drive letter) is picked up without a restart.

---

## If the Shuffle needs formatting

Windows sometimes leaves the volume in a bad state — the player appears, then
drops off, the app sees no music, or Windows nags you to format it. Format it as:

* **File system:** `FAT32`. If Windows only offers `FAT`, that's fine too.
  **Never `exFAT` or `NTFS`** — the Shuffle firmware can't read them.
* **Volume label:** `IPOD` (the app finds the player by this name).
* **Quick format:** yes.
* **Partitioning:** defaults — MBR, one partition.

Then plug it in and use *Connect an iPod* → pick the drive. The app creates
`iPod_Control/Music` and `iPod_Control/iTunes` on first use and writes a valid
empty index.

### Playlists

* A named batch becomes a playlist on the device.
* *Make playlists by → artist/album* additionally groups anything with 2+ matches
  from its ID3 tags.
* The "All Songs" master playlist is always rebuilt.

---

## How it works

* **Search / metadata:** `ytmusicapi` (unauthenticated web client). If it breaks, the
  app falls back to a plain `yt-dlp` search.
* **Download:** `yt-dlp` → best audio → ffmpeg → MP3 (128/192/256/320 kbps).
* **Tags:** `mutagen` writes title / artist / album / album artist.
* **Files:** `iPod_Control/Music/F00/Artist - Title.mp3`, FAT-safe names, 150 files
  per folder, `(2)` suffixes on collisions.
* **Database:** `iPod_Control/iTunes/iTunesSD` — the Shuffle 3G/4G format
  (`shdb`/`shth`/`shtr`/`hphs`/`lphs` chunks), written from scratch. The previous
  file is kept once as `iTunesSD.bak`.
* **Bookkeeping:** `.shuffle-sync.json` at the device root stores YouTube ids and
  playlist names. Delete it and the library is rebuilt from ID3 tags on next scan.
* **App state:** `data/state.json` (selected device, quality, playlist grouping).

Nothing is stored anywhere else except `data/tmp` during a download.

---

## Troubleshooting

**"Sign in to confirm you're not a bot" / downloads fail**
YouTube occasionally rate-limits anonymous access. Export a Netscape-format
`cookies.txt` from a browser where you're logged into YouTube and drop it in
`data/cookies.txt`. `yt-dlp` picks it up automatically.

**A track says "not available"**
It's region-locked, removed, or a members-only upload. Nothing to fix locally.

**The Shuffle shows no songs after copying**
Press *Rebuild index*. If it still shows nothing, check that the device wasn't
mounted by iTunes in the meantime, and that you ejected before unplugging.

**Playlists are announced as "Playlist 1", "Playlist 2"…**
VoiceOver prompts are not generated (the index has the voice-over flag off). Playback
and navigation all work; only the spoken names are missing.

**The drive keeps disappearing / Windows logs "error … paging operation"**
That's the USB link dropping, not the app. In order: use a port directly on the
motherboard (not a hub or front panel), try another cable, and let the player charge
for half an hour — a deeply discharged Shuffle cycles connect/disconnect. Also
disable *USB selective suspend* in the power plan, and quit anything that forwards
USB devices over the network (VirtualHere, Parsec's USB sharing) — those can claim
and release the device.

**Windows: "device is busy" / eject fails**
Close Explorer windows pointing at the iPod and try *Eject* again, or use Windows'
*Safely Remove Hardware*.

**Want to start over on the device?**
*Erase all* in the app deletes every audio file in `iPod_Control/Music` and rebuilds
an empty index. Or format the Shuffle as **FAT32** (not exFAT/NTFS) and launch the app
again — it recreates the folders.

---

## Notes

* Files are plain MP3s; the 4th-gen Shuffle plays up to 320 kbps.
* Very long titles are trimmed so the path stays inside FAT limits.
* The app only listens on `127.0.0.1` — it is not reachable from your network.
* No telemetry, no accounts.

**A word on downloading:** this app converts YouTube Music streams locally. That's
likely against YouTube's terms of service, and downloading copyrighted music without
permission may be illegal where you live. Use it for content you own or are licensed
to download.
