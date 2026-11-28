"""Local operator API. Run uvicorn gativision.api:app on loopback."""
import asyncio
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import store
from .lane import lane
from .vision import ROOT, PATTERN, locate, recognize, weights


@asynccontextmanager
async def lifespan(app):
    store.initialize()
    weights()
    try:
        yield
    finally:
        await run_in_threadpool(lane.stop)


app = FastAPI(title="GatiVision", version="1.0", lifespan=lifespan)


@app.exception_handler(store.Conflict)
async def conflict(request, exc):
    return JSONResponse({"detail": str(exc)}, 409)


@app.exception_handler(KeyError)
async def missing(request, exc):
    return JSONResponse({"detail": "Record not found"}, 404)


def process(key, kind, raw, source):
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > 2_000_000:
                raise HTTPException(413, "Crop exceeds 2 megapixels")
            crop = locate(image) if source == "frame" else image
            prediction = (recognize(crop) if crop is not None else
                          {"candidate": "", "score": 0.0, "reason": "localization"})
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError, ValueError) as exc:
        raise HTTPException(422, "Invalid PNG or JPEG") from exc
    return store.record(key, kind, raw, prediction, source=source)


@app.post("/scans/{event_id}", openapi_extra={"requestBody": {"required": True, "content": {
    media: {"schema": {"type": "string", "format": "binary"}} for media in ("image/png", "image/jpeg")
}}})
async def scan(event_id: UUID, kind: Literal["toll", "parking_entry", "parking_exit"], request: Request,
               source: Literal["crop", "frame"] = "crop"):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 2_000_000:
            raise HTTPException(413, "Upload exceeds 2 MB")
        raw.extend(chunk)
    return await run_in_threadpool(process, str(event_id), kind, bytes(raw), source)


@app.get("/scans")
def scans(status: Literal["posted", "review", "dismissed"] | None = None, limit: int = 50):
    with store.database() as db:
        rows = db.execute("""SELECT id FROM scans WHERE (? IS NULL OR status=?)
                             ORDER BY at DESC,rowid DESC LIMIT ?""", (status, status, max(1, min(limit, 200))))
        return [store.get_scan(db, row[0]) for row in rows]


@app.get("/scans/{event_id}/image")
def evidence(event_id: UUID):
    with store.database() as db:
        row = db.execute("SELECT image FROM scans WHERE id=?", (str(event_id),)).fetchone()
        if not row or not row[0]:
            raise HTTPException(404, "No pending evidence")
        return Response(row[0], media_type="image/png" if row[0].startswith(b"\x89PNG") else "image/jpeg")


class Decision(BaseModel):
    plate: str | None = Field(default=None, pattern="^" + PATTERN.pattern + "$")
    note: str = Field(min_length=1, max_length=300)


@app.post("/scans/{event_id}/review")
def review(event_id: UUID, decision: Decision):
    if not decision.note.strip():
        raise HTTPException(422, "Enter a review note")
    return store.review(str(event_id), decision.plate, decision.note.strip())


@app.get("/vehicles/{plate}")
def vehicle(plate: str):
    with store.database() as db:
        return store.vehicle(db, plate.upper())


class Settlement(BaseModel):
    plate: str = Field(pattern="^" + PATTERN.pattern + "$")
    amount_paise: int = Field(gt=0, strict=True)


@app.post("/simulated-payments/{receipt_id}")
def settle(receipt_id: UUID, settlement: Settlement):
    return store.settle(str(receipt_id), settlement.plate, settlement.amount_paise)


CONSOLE = ROOT / "gativision/console"
app.mount("/console", StaticFiles(directory=CONSOLE), name="console")


@app.get("/", include_in_schema=False)
def console():
    return FileResponse(CONSOLE / "index.html")


@app.get("/lane")
def lane_status():
    return lane.snapshot()


@app.post("/lane/start")
def start_capture(source: Literal["demo", "configured"]):
    try:
        return lane.start(source)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, "Could not open the input or start FFmpeg") from exc


@app.post("/lane/stop")
def stop_capture():
    return lane.stop()


@app.get("/lane/preview")
async def preview():
    async def frames():
        previous = -1
        while True:
            with lane.lock:
                sequence, image = lane.sequence, lane.picture
                active = lane.status["state"] in ("starting", "running", "stopping")
            if image and sequence != previous:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + image + b"\r\n"
                previous = sequence
            if not active:
                yield b"--frame--\r\n"
                return
            await asyncio.sleep(0.10)
    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})
