"""Shuffle Sync — local web app for putting YouTube Music songs on an
iPod Shuffle (3rd/4th gen).
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import downloads, ipod, ytm

APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
DATA_DIR = APP_DIR / "data"
STATE_FILE = DATA_DIR / "state.json"

DEFAULTS = {
    "device": None,
    "quality": "192",
    "group_by": "",
    "volume_gain": 0,
}
PUBLIC_SETTINGS = tuple(k for k in DEFAULTS if k != "device")


@asynccontextmanager
async def lifespan(_: FastAPI):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="Shuffle Sync", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
manager = downloads.DownloadManager()


# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------

def load_state() -> dict:
    state = dict(DEFAULTS)
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state.update(json.load(f))
    except (OSError, ValueError):
        pass
    return state


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = str(STATE_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def resolve_device(state: dict | None = None) -> str | None:
    state = state or load_state()
    path = state.get("device")
    if path and ipod.is_ipod(path):
        return path
    found = ipod.find_default_device()
    if found:
        state["device"] = found
        save_state(state)
    return found


def require_shuffle(path: str) -> dict:
    info = ipod.device_info(path)
    if info["kind"] != "shuffle":
        raise HTTPException(
            status_code=409,
            detail=("This device uses the old iTunesDB format (iPod classic / nano / "
                    "touch). Shuffle Sync only writes the iTunesSD database used by the "
                    "3rd and 4th generation iPod Shuffle."),
        )
    return info


# --------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------

class SelectBody(BaseModel):
    path: str


class SearchBody(BaseModel):
    q: str
    kind: str = "songs"
    limit: int = 25


class ResolveBody(BaseModel):
    url: str


class DownloadBody(BaseModel):
    items: list[dict]
    playlist: str | None = None


class TrackBody(BaseModel):
    rel: str


class WipeBody(BaseModel):
    confirm: bool = False


class SettingsBody(BaseModel):
    quality: str | None = None
    group_by: str | None = None
    volume_gain: int | None = None


# --------------------------------------------------------------------------
# pages
# --------------------------------------------------------------------------

@app.get("/")
async def index():
    return FileResponse(str(WEB_DIR / "index.html"))


@app.get("/api/state")
async def get_state():
    state = load_state()
    device = resolve_device(state)
    devices = ipod.list_devices()
    payload = {
        "device": ipod.device_info(device) if device else None,
        "devices": devices,
        "settings": {k: state.get(k) for k in PUBLIC_SETTINGS},
    }
    if device:
        tracks, _ = await asyncio.to_thread(ipod.read_library, device)
        payload["library"] = {"tracks": tracks, **ipod.library_summary(tracks)}
    else:
        payload["library"] = {"tracks": [], "count": 0, "bytes": 0, "duration": 0}
    return payload


@app.get("/api/device")
async def get_device():
    """Cheap device check used by the UI's reconnect polling."""
    device = resolve_device()
    return {"device": ipod.device_info(device) if device else None}


@app.post("/api/select")
async def select_device(body: SelectBody):
    path = os.path.abspath(os.path.expanduser(body.path.strip().strip('"')))
    if not os.path.isdir(path):
        raise HTTPException(status_code=400, detail="That folder does not exist.")
    if not ipod.is_ipod(path):
        raise HTTPException(
            status_code=400,
            detail=("That drive doesn't look like an iPod. Pick the Shuffle's own drive, "
                    "or rename the volume to IPOD (right-click the drive → Rename)."),
        )
    state = load_state()
    state["device"] = path
    save_state(state)
    await asyncio.to_thread(ipod.ensure_structure, path)
    return await get_state()


@app.post("/api/device/eject")
async def eject():
    state = load_state()
    device = resolve_device(state)
    if not device:
        raise HTTPException(status_code=400, detail="No iPod selected")
    try:
        await asyncio.to_thread(ipod.safe_eject, device)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Eject failed: {exc}")
    return {"ok": True}


@app.get("/api/library")
async def get_library():
    device = resolve_device()
    if not device:
        raise HTTPException(status_code=400, detail="No iPod connected")
    tracks, _ = await asyncio.to_thread(ipod.read_library, device)
    return {"device": ipod.device_info(device), "tracks": tracks,
            **ipod.library_summary(tracks)}


@app.post("/api/library/rebuild")
async def rebuild_library():
    device = resolve_device()
    if not device:
        raise HTTPException(status_code=400, detail="No iPod connected")
    require_shuffle(device)
    state = load_state()
    try:
        summary = await asyncio.to_thread(ipod.rebuild, device, state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Database update failed: {exc}")
    tracks, _ = await asyncio.to_thread(ipod.read_library, device)
    return {"summary": summary, "device": ipod.device_info(device),
            "tracks": tracks, **ipod.library_summary(tracks)}


@app.post("/api/library/track")
async def delete_track(body: TrackBody):
    device = resolve_device()
    if not device:
        raise HTTPException(status_code=400, detail="No iPod connected")
    state = load_state()
    try:
        await asyncio.to_thread(ipod.delete_track, device, body.rel)
        await asyncio.to_thread(ipod.rebuild, device, state)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    tracks, _ = await asyncio.to_thread(ipod.read_library, device)
    return {"device": ipod.device_info(device), "tracks": tracks,
            **ipod.library_summary(tracks)}


@app.post("/api/library/wipe")
async def wipe(body: WipeBody):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmation required")
    device = resolve_device()
    if not device:
        raise HTTPException(status_code=400, detail="No iPod connected")
    state = load_state()
    removed = await asyncio.to_thread(ipod.wipe_library, device)
    await asyncio.to_thread(ipod.rebuild, device, state)
    tracks, _ = await asyncio.to_thread(ipod.read_library, device)
    return {"removed": removed, "device": ipod.device_info(device),
            "tracks": tracks, **ipod.library_summary(tracks)}


@app.get("/api/settings")
async def get_settings():
    return load_state()


@app.post("/api/settings")
async def set_settings(body: SettingsBody):
    state = load_state()
    if body.quality is not None:
        if body.quality not in ("128", "192", "256", "320"):
            raise HTTPException(status_code=400, detail="Quality must be 128/192/256/320")
        state["quality"] = body.quality
    if body.group_by is not None:
        if body.group_by not in ("", "artist", "album"):
            raise HTTPException(status_code=400, detail="Invalid grouping")
        state["group_by"] = body.group_by
    if body.volume_gain is not None:
        state["volume_gain"] = max(0, min(99, int(body.volume_gain)))
    save_state(state)
    device = state.get("device")
    if device and ipod.is_ipod(device) and ipod.device_info(device)["kind"] == "shuffle":
        await asyncio.to_thread(ipod.rebuild, device, state)
    return {k: state.get(k) for k in PUBLIC_SETTINGS}


# --------------------------------------------------------------------------
# search / resolve
# --------------------------------------------------------------------------

@app.post("/api/search")
async def search(body: SearchBody):
    try:
        result = await asyncio.to_thread(ytm.search, body.q, body.kind, body.limit)
    except ytm.MusicLookupError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return result


@app.post("/api/resolve")
async def resolve(body: ResolveBody):
    try:
        return await asyncio.to_thread(ytm.resolve, body.url)
    except ytm.MusicLookupError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --------------------------------------------------------------------------
# downloads
# --------------------------------------------------------------------------

@app.post("/api/download")
async def download(body: DownloadBody):
    device = resolve_device()
    if not device:
        raise HTTPException(status_code=400, detail="No iPod connected")
    require_shuffle(device)
    items = [i for i in body.items if i.get("id") or i.get("url")]
    if not items:
        raise HTTPException(status_code=400, detail="Nothing to download")

    state = load_state()
    settings = dict(state)
    settings["playlist"] = (body.playlist or "").strip()
    job = manager.start(device, items, settings)
    return {"job": job.id, "total": len(items)}


@app.get("/api/jobs/{job_id}")
async def job_snapshot(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    return {"state": job.state, "stats": job.stats,
            "events": job.history[-200:] if hasattr(job, "history") else []}


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/api/jobs/{job_id}/stream")
async def job_stream(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")

    async def gen():
        yield ": connected\n\n"
        while True:
            try:
                event = await asyncio.wait_for(job.queue.get(), timeout=20)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            yield _sse(event)
            if event.get("type") == "finished":
                return

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


@app.post("/api/jobs/{job_id}/cancel")
async def job_cancel(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    job.cancel.set()
    return {"ok": True}


@app.exception_handler(Exception)
async def unhandled(request, exc):  # pragma: no cover
    return JSONResponse(status_code=500, content={"detail": str(exc)})

