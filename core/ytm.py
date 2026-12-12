"""YouTube Music search / link resolution.

Uses ytmusicapi's unauthenticated web client, with a yt-dlp search fallback
for when YouTube changes something and ytmusicapi breaks.
"""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlparse, parse_qs

_client = None


class MusicLookupError(Exception):
    """Raised for anything user-facing in this module."""


def client():
    global _client
    if _client is None:
        from ytmusicapi import YTMusic
        _client = YTMusic()
    return _client


def _thumb(thumbnails, fallback: str = "") -> str:
    if not thumbnails:
        return fallback
    best = max(thumbnails, key=lambda t: (t.get("width") or 0))
    return best.get("url") or fallback


def _names(artists) -> str:
    if not artists:
        return ""
    out = []
    for a in artists:
        name = a.get("name") if isinstance(a, dict) else str(a)
        if name:
            out.append(name)
    return ", ".join(dict.fromkeys(out))


def _song(x: dict) -> dict:
    return {
        "id": x.get("videoId") or "",
        "title": (x.get("title") or "Unknown").strip(),
        "artist": _names(x.get("artists")) or (x.get("author") or ""),
        "album": ((x.get("album") or {}).get("name") if isinstance(x.get("album"), dict) else "") or "",
        "duration": int(x.get("duration_seconds") or 0),
        "thumb": _thumb(x.get("thumbnails")),
        "explicit": bool(x.get("isExplicit")),
    }


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------

@lru_cache(maxsize=128)
def _search_cached(query: str, kind: str, limit: int) -> tuple:
    y = client()
    results = []

    if kind == "songs":
        for x in y.search(query, filter="songs", limit=limit):
            item = _song(x)
            if item["id"]:
                results.append(item)

    elif kind == "albums":
        for x in y.search(query, filter="albums", limit=limit):
            if not x.get("browseId"):
                continue
            results.append({
                "browseId": x["browseId"],
                "type": "album",
                "title": x.get("title") or "Unknown",
                "artist": _names(x.get("artists")),
                "meta": str(x.get("year") or ""),
                "count": x.get("trackCount") or 0,
                "thumb": _thumb(x.get("thumbnails")),
            })

    elif kind == "playlists":
        for x in y.search(query, filter="playlists", limit=limit):
            if not x.get("browseId"):
                continue
            results.append({
                "browseId": x["browseId"],
                "type": "playlist",
                "title": x.get("title") or "Unknown",
                "artist": (x.get("author") or ""),
                "meta": "",
                "count": x.get("itemCount") or 0,
                "thumb": _thumb(x.get("thumbnails")),
            })

    return tuple(results)


def _ytdlp_fallback_search(query: str, limit: int) -> list[dict]:
    import yt_dlp
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False) or {}
    items = []
    for e in info.get("entries") or []:
        if not e:
            continue
        items.append({
            "id": e.get("id") or "",
            "title": (e.get("title") or "Unknown").strip(),
            "artist": (e.get("artist") or e.get("uploader") or e.get("channel") or ""),
            "album": "",
            "duration": int(e.get("duration") or 0),
            "thumb": _thumb(e.get("thumbnails")),
            "explicit": False,
        })
    return items


def search(query: str, kind: str = "songs", limit: int = 25) -> dict:
    """Search YouTube Music. kind: songs | albums | playlists."""
    query = (query or "").strip()
    if not query:
        return {"source": "none", "items": []}
    limit = max(1, min(50, int(limit)))
    kind = kind if kind in ("songs", "albums", "playlists") else "songs"

    try:
        items = list(_search_cached(query, kind, limit))
        return {"source": "ytmusic", "items": items}
    except Exception as exc:  # network / schema drift
        if kind == "songs":
            try:
                return {"source": "youtube", "items": _ytdlp_fallback_search(query, limit)}
            except Exception:
                pass
        raise MusicLookupError(
            "Could not search YouTube Music. Check your connection and try again."
        ) from exc


# --------------------------------------------------------------------------
# link / collection resolution
# --------------------------------------------------------------------------

_VIDEO_RE = re.compile(r"(?:v=|/shorts/|/live/|youtu\.be/)([A-Za-z0-9_-]{11})")
_BROWSE_RE = re.compile(r"\b(MPRE[A-Za-z0-9_-]{10,})\b")
_RAW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_RAW_PL_RE = re.compile(r"^(?:VL)?(PL|OLAK5uy|RD|UU|LL)[A-Za-z0-9_-]{8,}$")


def _item_from_song(song: dict, thumb: str = "") -> dict:
    return {
        "id": song.get("videoId") or "",
        "title": (song.get("title") or "Unknown").strip(),
        "artist": _names(song.get("artists")),
        "album": ((song.get("album") or {}).get("name") if isinstance(song.get("album"), dict) else "") or "",
        "duration": int(song.get("duration_seconds") or 0),
        "thumb": _thumb(song.get("thumbnails"), thumb),
        "explicit": bool(song.get("isExplicit")),
    }


def _resolve_song(video_id: str) -> dict:
    y = client()
    try:
        song = y.get_song(video_id)
        details = song.get("videoDetails") or {}
        item = {
            "id": video_id,
            "title": details.get("title") or "Unknown",
            "artist": details.get("author") or "",
            "album": "",
            "duration": int(details.get("lengthSeconds") or 0),
            "thumb": _thumb((details.get("thumbnail") or {}).get("thumbnails")),
            "explicit": False,
        }
        # get_song's videoDetails is thin; prefer the watch playlist metadata
        try:
            wp = y.get_watch_playlist(video_id, limit=1)
            tracks = wp.get("tracks") or []
            if tracks:
                rich = _item_from_song(tracks[0], item["thumb"])
                if rich["album"]:
                    item["album"] = rich["album"]
                if rich["artist"]:
                    item["artist"] = rich["artist"]
                if rich["duration"]:
                    item["duration"] = rich["duration"]
        except Exception:
            pass
        return item
    except Exception:
        pass

    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://music.youtube.com/watch?v={video_id}", download=False)
    return {
        "id": video_id,
        "title": info.get("title") or "Unknown",
        "artist": info.get("artist") or info.get("creator") or info.get("uploader") or "",
        "album": info.get("album") or "",
        "duration": int(info.get("duration") or 0),
        "thumb": _thumb(info.get("thumbnails")),
        "explicit": False,
    }


def _resolve_playlist(playlist_id: str) -> dict:
    y = client()
    data = y.get_playlist(playlist_id, limit=500)
    fallback_thumb = _thumb(data.get("thumbnails"))
    items = []
    for t in data.get("tracks") or []:
        if not t or not t.get("videoId"):
            continue
        item = _item_from_song(t, fallback_thumb)
        if item["id"]:
            items.append(item)
    return {
        "kind": "playlist",
        "title": data.get("title") or "Playlist",
        "subtitle": data.get("author") or "",
        "thumb": fallback_thumb,
        "items": items,
    }


def _resolve_album(browse_id: str) -> dict:
    y = client()
    data = y.get_album(browse_id)
    fallback_thumb = _thumb(data.get("thumbnails"))
    album_name = data.get("title") or ""
    artist = _names(data.get("artists"))
    items = []
    for t in data.get("tracks") or []:
        if not t or not t.get("videoId"):
            continue
        item = _item_from_song(t, fallback_thumb)
        item["album"] = item["album"] or album_name
        item["artist"] = item["artist"] or artist
        if item["id"]:
            items.append(item)
    return {
        "kind": "album",
        "title": album_name or "Album",
        "subtitle": " · ".join(x for x in [artist, str(data.get("year") or "")] if x),
        "thumb": fallback_thumb,
        "items": items,
    }


def resolve(text: str) -> dict:
    """Resolve a pasted URL / id into a single song or a whole collection."""
    text = (text or "").strip()
    if not text:
        raise MusicLookupError("Nothing to resolve")

    parsed = urlparse(text if "://" in text else "")
    query = parse_qs(parsed.query) if parsed.query else {}

    list_id = (query.get("list") or [None])[0]
    if list_id and not list_id.startswith("RD"):
        return _resolve_playlist(list_id)

    video_id = None
    m = _VIDEO_RE.search(text)
    if m:
        video_id = m.group(1)
    elif _RAW_ID_RE.match(text):
        video_id = text
    elif list_id:
        return _resolve_playlist(list_id)

    if video_id:
        return {"kind": "song", "items": [_resolve_song(video_id)]}

    m = _BROWSE_RE.search(text)
    if m:
        return _resolve_album(m.group(1))
    if _RAW_PL_RE.match(text):
        return _resolve_playlist(text)

    raise MusicLookupError("That does not look like a YouTube or YouTube Music link")

