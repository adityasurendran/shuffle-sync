"""iPod Shuffle (3rd/4th gen) device access + iTunesSD database writer.

The Shuffle does not use the binary iTunesDB: it reads a flat index file at
iPod_Control/iTunes/iTunesSD ("shdb"/"shth"/"shtr"/"hphs"/"lphs" chunks).
Format documented by the shuffle3db research, mirrored in
nims11/IPod-Shuffle-4g docs.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import struct
import subprocess
from ctypes import wintypes

AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".wav", ".aac"}

MANIFEST_NAME = ".shuffle-sync.json"
TRACK_CHUNK_LEN = 0x174  # 372 bytes
MAX_FILES_PER_DIR = 150
MAX_DB_PATH_BYTES = 255

WINDOWS = os.name == "nt"


# --------------------------------------------------------------------------
# low level Windows helpers
# --------------------------------------------------------------------------

def _volume_label(root: str) -> str:
    if not WINDOWS:
        return ""
    try:
        label = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        serial = wintypes.DWORD()
        maxlen = wintypes.DWORD()
        flags = wintypes.DWORD()
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), label, 261,
            ctypes.byref(serial), ctypes.byref(maxlen), ctypes.byref(flags),
            fs, 261,
        )
        return label.value if ok else ""
    except Exception:
        return ""


def _model_number(root: str) -> str:
    """Shuffle 4G exposes iPod_Control/Device/SysInfo (sometimes)."""
    for name in ("SysInfo", "SysInfoExtended"):
        p = os.path.join(root, "iPod_Control", "Device", name)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, "r", errors="replace") as f:
                text = f.read(4000)
        except OSError:
            continue
        for line in text.splitlines():
            if "ModelNumStr" in line or "ModelNumber" in line:
                value = line.split(">", 1)[-1].split("<", 1)[0].strip() or line.split(":", 1)[-1].strip()
                if value:
                    return value
    return ""


def _system_drive_letters() -> list[str]:
    if not WINDOWS:
        return []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:
        return []
    return [chr(ord("A") + i) for i in range(26) if mask & (1 << i)]


# --------------------------------------------------------------------------
# device discovery
# --------------------------------------------------------------------------

def _quick_stats(root: str) -> tuple[int, int]:
    count = 0
    size = 0
    music = os.path.join(root, "iPod_Control", "Music")
    for dirpath, dirnames, filenames in os.walk(music):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith("."):
                continue
            if os.path.splitext(fn)[1].lower() in AUDIO_EXT:
                try:
                    size += os.path.getsize(os.path.join(dirpath, fn))
                    count += 1
                except OSError:
                    pass
    return count, size


def device_info(root: str) -> dict:
    root = os.path.abspath(root)
    itunes = os.path.join(root, "iPod_Control", "iTunes")
    info = {
        "path": root,
        "letter": (os.path.splitdrive(root)[0] or "") or None,
        "label": _volume_label(os.path.splitdrive(root)[0] + "\\") if os.path.splitdrive(root)[0] else "",
        "has_control": os.path.isdir(os.path.join(root, "iPod_Control")),
        "has_sd": os.path.isfile(os.path.join(itunes, "iTunesSD")),
        "has_db": os.path.isfile(os.path.join(itunes, "iTunesDB")),
        "model": _model_number(root),
    }
    try:
        usage = shutil.disk_usage(root)
        info.update(total=usage.total, used=usage.used, free=usage.free)
    except OSError:
        info.update(total=None, used=None, free=None)

    # A classic/nano/touch keeps its songs in iTunesDB. Writing an iTunesSD
    # there would be useless, and worse, confusing.
    info["kind"] = "other" if (info["has_db"] and not info["has_sd"]) else "shuffle"
    info["fresh"] = not info["has_control"]
    count, size = _quick_stats(root)
    info["track_count"] = count
    info["music_bytes"] = size
    return info


def is_ipod(path: str) -> bool:
    """True for a Shuffle root: has iPod_Control, or is a drive labelled IPOD."""
    if not path:
        return False
    root = os.path.abspath(path)
    if not os.path.isdir(root):
        return False
    if os.path.isdir(os.path.join(root, "iPod_Control")):
        return True
    drive, tail = os.path.splitdrive(root)
    return tail in ("\\", "") and bool(drive) and _volume_label(drive + "\\").strip().upper() == "IPOD"


def list_devices() -> list[dict]:
    found = []
    for letter in _system_drive_letters():
        root = f"{letter}:\\"
        if not is_ipod(root):
            continue
        try:
            found.append(device_info(root))
        except Exception:
            continue
    return found


def find_default_device() -> str | None:
    devices = list_devices()
    for d in devices:
        if d["label"].strip().upper() == "IPOD":
            return d["path"]
    if devices:
        return devices[0]["path"]
    return None


def ensure_structure(root: str) -> None:
    """Create the folders a freshly formatted Shuffle needs."""
    for sub in ("iPod_Control", "iPod_Control/Music", "iPod_Control/iTunes"):
        os.makedirs(os.path.join(root, *sub.split("/")), exist_ok=True)


def safe_eject(root: str) -> None:
    if not WINDOWS:
        raise RuntimeError("Eject is only implemented on Windows")
    drive = os.path.splitdrive(os.path.abspath(root))[0]
    if not drive:
        raise RuntimeError("Not a drive root")
    script = (
        "$ErrorActionPreference='Stop';"
        "$sh = New-Object -ComObject Shell.Application;"
        f"$item = $sh.Namespace(17).ParseName('{drive}');"
        "if ($item -eq $null) { throw 'drive not found' };"
        "$item.InvokeVerb('Eject')"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True, capture_output=True, timeout=30,
        creationflags=0x08000000 if WINDOWS else 0,
    )


# --------------------------------------------------------------------------
# manifest (keeps YouTube ids + playlist names between runs)
# --------------------------------------------------------------------------

def _manifest_path(root: str) -> str:
    return os.path.join(root, MANIFEST_NAME)


def load_manifest(root: str) -> dict:
    try:
        with open(_manifest_path(root), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("tracks"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "tracks": {}}


def save_manifest(root: str, data: dict) -> None:
    tmp = _manifest_path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _manifest_path(root))


# --------------------------------------------------------------------------
# library scanning
# --------------------------------------------------------------------------

def _read_tags(path: str) -> dict:
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path, easy=True)
        if audio is None:
            raise ValueError("unsupported")
        get = lambda k: (audio.get(k) or [""])[0]
        duration = getattr(getattr(audio, "info", None), "length", 0) or 0
        return {
            "title": get("title").strip(),
            "artist": get("artist").strip(),
            "album": get("album").strip(),
            "duration": float(duration),
        }
    except Exception:
        base = os.path.splitext(os.path.basename(path))[0]
        artist, title = "", base
        if " - " in base:
            artist, title = base.split(" - ", 1)
        return {"title": title.strip(), "artist": artist.strip(), "album": "", "duration": 0.0}


def _iter_audio(root: str):
    music = os.path.join(root, "iPod_Control", "Music")
    if not os.path.isdir(music):
        return
    for dirpath, dirnames, filenames in os.walk(music):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames, key=str.lower):
            if fn.startswith("."):
                continue
            if os.path.splitext(fn)[1].lower() in AUDIO_EXT:
                yield os.path.join(dirpath, fn)


def read_library(root: str) -> tuple[list[dict], dict]:
    """Scan the device and reconcile with the manifest."""
    manifest = load_manifest(root)
    known = manifest["tracks"]
    tracks = []
    seen = set()

    for full in _iter_audio(root):
        rel = os.path.relpath(full, root).replace(os.sep, "/")
        try:
            st = os.stat(full)
        except OSError:
            continue
        tags = _read_tags(full)
        entry = known.get(rel, {})
        track = {
            "rel": rel,
            "name": os.path.basename(full),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "title": tags["title"] or os.path.splitext(os.path.basename(full))[0],
            "artist": tags["artist"] or entry.get("artist", ""),
            "album": tags["album"] or entry.get("album", ""),
            "duration": tags["duration"] or entry.get("duration", 0) or 0,
            "videoId": entry.get("videoId", ""),
            "playlist": entry.get("playlist", ""),
            "added": entry.get("added", ""),
        }
        tracks.append(track)
        seen.add(rel)

    # prune stale manifest rows
    removed = [k for k in known if k not in seen]
    for k in removed:
        known.pop(k, None)

    tracks.sort(key=lambda t: (
        (t["artist"] or "~").lower(),
        (t["album"] or "~").lower(),
        (t["title"] or "~").lower(),
        t["rel"].lower(),
    ))
    return tracks, manifest


def library_summary(tracks: list[dict]) -> dict:
    return {
        "count": len(tracks),
        "bytes": sum(t["size"] for t in tracks),
        "duration": sum(float(t.get("duration") or 0) for t in tracks),
    }


def delete_track(root: str, rel: str) -> None:
    target = os.path.abspath(os.path.join(root, rel.replace("/", os.sep)))
    music = os.path.abspath(os.path.join(root, "iPod_Control", "Music"))
    if not target.startswith(music + os.sep):
        raise ValueError("Refusing to delete a file outside iPod_Control/Music")
    if os.path.isfile(target):
        os.remove(target)
    manifest = load_manifest(root)
    manifest["tracks"].pop(rel, None)
    save_manifest(root, manifest)


def wipe_library(root: str) -> int:
    n = 0
    for full in list(_iter_audio(root)):
        try:
            os.remove(full)
            n += 1
        except OSError:
            pass
    save_manifest(root, {"version": 1, "tracks": {}})
    return n


# --------------------------------------------------------------------------
# iTunesSD writer
# --------------------------------------------------------------------------

def _pack_track(track: dict, gain: int) -> bytes:
    rel = track["rel"]
    raw = ("/" + rel.lstrip("/")).encode("utf-8")
    if len(raw) > MAX_DB_PATH_BYTES:
        raise ValueError(f"path too long for iTunesSD ({len(raw)}B): {rel}")
    duration_ms = int(float(track.get("duration") or 0) * 1000)
    dbid = hashlib.md5(rel.encode("utf-8")).digest()[:8]
    lower = rel.lower()
    filetype = 2 if lower.endswith((".m4a", ".m4b", ".aac")) else 4 if lower.endswith(".wav") else 1
    fmt = "<4sIIIII256sIBBBB" + "I" * 7 + "HHQ8sI32s"
    return struct.pack(
        fmt,
        b"rths",            # header id
        TRACK_CHUNK_LEN,    # chunk length
        0,                  # start_at_pos_ms
        duration_ms,        # stop_at_pos_ms
        gain,               # volume gain
        filetype,           # 1 = mp3, 2 = aac
        raw,                # path relative to the iPod root
        0,                  # bookmark
        1,                  # dontskip
        0,                  # remember
        0,                  # unintalbum
        0,                  # unknown
        0x200,              # pregap
        0x200,              # postgap
        0,                  # numsamples
        0,                  # unknown2
        0,                  # gapless
        0,                  # unknown3
        0,                  # albumid
        1,                  # track number
        0,                  # disc number
        0,                  # unknown4
        dbid,
        0,                  # artistid
        b"\x00" * 32,
    )


def _pack_playlist(name: str, indices: list[int], master: bool) -> bytes:
    dbid = b"\x00" * 8 if master else hashlib.md5(name.encode("utf-8")).digest()[:8]
    body = b"".join(struct.pack("<I", i) for i in indices)
    header = struct.pack(
        "<4sIII8sI16s",
        b"lphs",
        44 + len(body),
        len(indices),
        len(indices),
        dbid,
        1 if master else 2,   # list type
        b"\x00" * 16,
    )
    return header + body


def build_database(root: str, tracks: list[dict], playlists: list[tuple[str, list[dict]]],
                   *, volume_gain: int = 0) -> dict:
    if len(tracks) > 60000:
        raise ValueError("too many tracks")

    by_rel = {t["rel"]: i for i, t in enumerate(tracks)}
    track_chunks = [_pack_track(t, volume_gain) for t in tracks]

    header_len = 64
    track_header_len = 20 + 4 * len(tracks)
    track_data_len = sum(len(c) for c in track_chunks)
    playlist_header_offset = header_len + track_header_len + track_data_len

    # --- track header ---
    track_header = struct.pack(
        "<4sIIQ", b"hths", track_header_len, len(tracks), 0
    )
    offset = header_len + track_header_len
    for chunk in track_chunks:
        track_header += struct.pack("<I", offset)
        offset += len(chunk)

    # --- playlists (master first) ---
    pl_chunks = [
        _pack_playlist("all", [i for i in range(len(tracks))], master=True)
    ]
    for name, ts in playlists:
        indices = [by_rel[t["rel"]] for t in ts if t["rel"] in by_rel]
        if indices:
            pl_chunks.append(_pack_playlist(name, indices, master=False))

    playlist_header = struct.pack(
        "<4sII2s2s2s2s",
        b"hphs",
        20 + 4 * len(pl_chunks),
        len(pl_chunks),
        b"\xff\xff",
        b"\x01\x00",
        b"\xff\xff",
        b"\x00\x00",
    )
    offset = playlist_header_offset + 20 + 4 * len(pl_chunks)
    for chunk in pl_chunks:
        playlist_header += struct.pack("<I", offset)
        offset += len(chunk)

    # --- top level ---
    db_header = struct.pack(
        "<4sIIIIQBBHIII20s",
        b"bdhs",
        0x02000003,             # version
        64,                      # header length
        len(tracks),
        len(pl_chunks),
        0,
        0,                       # max volume (0 = unlimited)
        0,                       # voiceover enabled
        0,
        len(tracks),             # tracks without podcasts
        64,                      # track header offset
        playlist_header_offset,
        b"\x00" * 20,
    )

    blob = db_header + track_header + b"".join(track_chunks) + playlist_header + b"".join(pl_chunks)

    itunes_dir = os.path.join(root, "iPod_Control", "iTunes")
    os.makedirs(itunes_dir, exist_ok=True)
    target = os.path.join(itunes_dir, "iTunesSD")
    tmp = target + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    if os.path.isfile(target) and not os.path.isfile(target + ".bak"):
        try:
            shutil.copy2(target, target + ".bak")
        except OSError:
            pass
    os.replace(tmp, target)

    return {
        "tracks": len(tracks),
        "playlists": len(pl_chunks),
        "bytes": len(blob),
        "path": target,
    }


def collect_playlists(tracks: list[dict], group_by: str | None) -> list[tuple[str, list[dict]]]:
    """Named playlists from the crate + optional artist/album grouping."""
    groups: dict[str, list[dict]] = {}
    for t in tracks:
        name = (t.get("playlist") or "").strip()
        if name:
            groups.setdefault(name, []).append(t)

    if group_by in ("artist", "album"):
        auto: dict[str, list[dict]] = {}
        for t in tracks:
            key = (t.get(group_by) or "").strip()
            if key:
                auto.setdefault(key, []).append(t)
        for key, items in auto.items():
            if len(items) >= 2 and key not in groups:
                groups[key] = items

    return sorted(groups.items(), key=lambda kv: kv[0].lower())


def rebuild(root: str, settings: dict | None = None) -> dict:
    settings = settings or {}
    tracks, manifest = read_library(root)
    playlists = collect_playlists(tracks, settings.get("group_by") or None)
    result = build_database(root, tracks, playlists,
                            volume_gain=int(settings.get("volume_gain") or 0))
    save_manifest(root, manifest)
    return result
