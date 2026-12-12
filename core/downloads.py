"""Download + transcode + copy pipeline, wrapped in a job with live events."""

from __future__ import annotations

import asyncio
import glob
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone

from . import ipod

TMP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "tmp")
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


class JobCancelled(Exception):
    pass


def sanitize(text: str, limit: int = 90) -> str:
    text = BAD_CHARS.sub("", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    text = text.rstrip(" .")
    if len(text) > limit:
        text = text[:limit].rstrip(" .")
    if not text:
        text = "Track"
    if text.lower() in RESERVED:
        text = "_" + text
    return text


def human_error(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "sign in" in low or "bot" in low or "cookies" in low:
        return ("YouTube asked for a sign-in check. Put a cookies.txt from your browser in "
                "the app's data folder and try again.")
    if "unavailable" in low or "not available" in low:
        return "This track is not available on YouTube Music (removed or region locked)."
    if "private" in low or "members-only" in low:
        return "This track is private or members-only."
    if "url" in low and "unsupported" in low:
        return "Unsupported URL."
    if "ffmpeg" in low:
        return "ffmpeg is missing or failed. Reinstall ffmpeg and try again."
    if "no space" in low or "errno 28" in low:
        return "The iPod is full."
    return msg.splitlines()[0][:300] if msg else "Download failed"


class Job:
    def __init__(self, total: int):
        self.id = uuid.uuid4().hex[:12]
        self.total = total
        self.state = "queued"
        self.queue: asyncio.Queue = asyncio.Queue()
        self.cancel = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stats = {"ok": 0, "failed": 0, "skipped": 0, "cancelled": 0}
        self.created = time.time()
        self.history: list[dict] = []

    def _push(self, event: dict) -> None:
        self.history.append(event)
        if len(self.history) > 600:
            del self.history[:-600]
        self.queue.put_nowait(event)

    def emit(self, event: dict) -> None:
        if self.loop is None:
            return
        try:
            self.loop.call_soon_threadsafe(self._push, event)
        except RuntimeError:
            pass


class DownloadManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def start(self, root: str, items: list[dict], settings: dict) -> Job:
        job = Job(len(items))
        job.loop = asyncio.get_running_loop()
        self.jobs[job.id] = job
        # keep the last ~20 jobs around for reconnects
        if len(self.jobs) > 20:
            for key in sorted(self.jobs, key=lambda k: self.jobs[k].created)[:5]:
                self.jobs.pop(key, None)
        job.task = asyncio.create_task(self._run(job, root, items, settings))
        return job

    async def _run(self, job: Job, root: str, items: list[dict], settings: dict) -> None:
        job.state = "running"
        job.emit({"type": "job", "state": "running", "total": job.total})
        known = {}
        done_ids: set[str] = set()
        try:
            _, manifest = await asyncio.to_thread(ipod.read_library, root)
            known = {v.get("videoId"): k for k, v in manifest.get("tracks", {}).items() if v.get("videoId")}
        except Exception:
            pass

        for index, item in enumerate(items):
            if job.cancel.is_set():
                job.stats["cancelled"] = job.total - index
                break

            title = item.get("title") or "Unknown"
            vid = item.get("id") or item.get("videoId") or ""

            already = vid in done_ids
            if vid and not already and vid in known:
                already = os.path.isfile(os.path.join(root, known[vid].replace("/", os.sep)))
            if already:
                job.stats["skipped"] += 1
                job.emit({"type": "item", "index": index, "state": "skipped",
                          "title": title, "message": "Already on the iPod"})
                continue

            job.emit({"type": "item", "index": index, "state": "starting", "title": title})
            try:
                event = await asyncio.to_thread(self._one, job, index, item, root, settings)
                job.stats["ok"] += 1
                if vid:
                    done_ids.add(vid)
                job.emit({"type": "item", "index": index, "state": "done", **event})
            except JobCancelled:
                job.stats["cancelled"] += 1
                job.emit({"type": "item", "index": index, "state": "cancelled", "title": title})
                break
            except Exception as exc:
                job.stats["failed"] += 1
                job.emit({"type": "item", "index": index, "state": "error",
                          "title": title, "error": human_error(exc)})

        if job.stats["ok"] or job.stats["failed"]:
            job.emit({"type": "status", "message": "Updating iPod database…"})
            try:
                summary = await asyncio.to_thread(ipod.rebuild, root, settings)
                job.emit({"type": "library", **summary})
            except Exception as exc:
                job.emit({"type": "warning", "message": f"Database not updated: {human_error(exc)}"})

        job.state = "done"
        job.emit({"type": "finished", "stats": job.stats, "cancelled": job.cancel.is_set()})

    # ------------------------------------------------------------------
    # runs in a worker thread
    # ------------------------------------------------------------------

    def _one(self, job: Job, index: int, item: dict, root: str, settings: dict) -> dict:
        import yt_dlp

        quality = str(settings.get("quality") or "192")
        video_id = item.get("id") or item.get("videoId")
        url = item.get("url") or (f"https://music.youtube.com/watch?v={video_id}" if video_id else "")

        usage = shutil.disk_usage(root)
        est = estimate_bytes(item.get("duration") or 0, quality)
        if usage.free < est + 15 * 1024 * 1024:
            raise OSError("No space left on the iPod")

        os.makedirs(TMP_DIR, exist_ok=True)
        for stale in glob.glob(os.path.join(TMP_DIR, f"{video_id or 'dl'}*")):
            try:
                os.remove(stale)
            except OSError:
                pass

        started = time.time()

        def hook(d):
            if job.cancel.is_set():
                raise JobCancelled()
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                pct = (done / total * 100) if total else 0
                job.emit({
                    "type": "item", "index": index, "state": "downloading",
                    "percent": round(pct, 1),
                    "speed": d.get("speed") or 0,
                    "eta": d.get("eta") or 0,
                })
            elif d.get("status") == "finished":
                job.emit({"type": "item", "index": index, "state": "processing",
                          "percent": 100})

        opts = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "format": "bestaudio/best",
            "outtmpl": os.path.join(TMP_DIR, "%(id)s.%(ext)s"),
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": quality,
            }],
            "progress_hooks": [hook],
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "updatetime": False,
        }
        cookies = os.path.join(os.path.dirname(TMP_DIR), "cookies.txt")
        if os.path.isfile(cookies):
            opts["cookiefile"] = cookies

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except JobCancelled:
            raise
        except Exception:
            if job.cancel.is_set():
                raise JobCancelled()
            raise

        produced = None
        for pattern in (f"{video_id}.mp3", f"{video_id}.*"):
            matches = [p for p in glob.glob(os.path.join(TMP_DIR, pattern)) if not p.endswith(".part")]
            if matches:
                produced = matches[0]
                break
        if not produced or not os.path.isfile(produced):
            raise RuntimeError("Download finished but no audio file was produced")

        meta = {
            "title": (item.get("title") or info.get("title") or "Unknown").strip(),
            "artist": (item.get("artist") or info.get("artist") or info.get("creator")
                       or info.get("uploader") or "").strip(),
            "album": (item.get("album") or info.get("album") or "").strip(),
            "duration": float(item.get("duration") or info.get("duration") or 0),
            "videoId": video_id or info.get("id") or "",
        }

        duration = _write_tags(produced, meta)
        if duration:
            meta["duration"] = duration

        dest = _destination(root, meta)
        try:
            shutil.move(produced, dest)
        except OSError:
            shutil.copy2(produced, dest)
            os.remove(produced)

        rel = os.path.relpath(dest, root).replace(os.sep, "/")
        _manifest_add(root, rel, meta, settings.get("playlist"))

        return {
            "title": meta["title"],
            "artist": meta["artist"],
            "rel": rel,
            "seconds": round(time.time() - started, 1),
            "size": os.path.getsize(dest),
        }


def estimate_bytes(duration: float, quality: str) -> int:
    try:
        kbps = int(quality)
    except ValueError:
        kbps = 192
    return int((duration or 180) * kbps * 1000 / 8) + 512 * 1024


def _write_tags(path: str, meta: dict) -> float:
    duration = 0.0
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path, easy=True)
        if audio is None:
            return duration
        audio["title"] = [meta["title"]]
        if meta["artist"]:
            audio["artist"] = [meta["artist"]]
            audio["albumartist"] = [meta["artist"]]
        if meta["album"]:
            audio["album"] = [meta["album"]]
        audio.save()
        info = getattr(audio, "info", None)
        duration = float(getattr(info, "length", 0) or 0)
    except Exception:
        pass
    return duration


def _music_dir(root: str) -> str:
    music = os.path.join(root, "iPod_Control", "Music")
    os.makedirs(music, exist_ok=True)
    for i in range(50):
        candidate = os.path.join(music, f"F{i:02d}")
        os.makedirs(candidate, exist_ok=True)
        with os.scandir(candidate) as it:
            if sum(1 for e in it if e.is_file()) < ipod.MAX_FILES_PER_DIR:
                return candidate
    return candidate


def _destination(root: str, meta: dict) -> str:
    stem = f"{meta['artist']} - {meta['title']}" if meta.get("artist") else meta["title"]
    stem = sanitize(stem)
    folder = _music_dir(root)
    candidate = os.path.join(folder, stem + ".mp3")
    n = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem} ({n}).mp3")
        n += 1
    return candidate


def _manifest_add(root: str, rel: str, meta: dict, playlist: str | None) -> None:
    manifest = ipod.load_manifest(root)
    manifest["tracks"][rel] = {
        "videoId": meta.get("videoId") or "",
        "title": meta.get("title") or "",
        "artist": meta.get("artist") or "",
        "album": meta.get("album") or "",
        "duration": meta.get("duration") or 0,
        "playlist": (playlist or "").strip(),
        "added": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    ipod.save_manifest(root, manifest)
