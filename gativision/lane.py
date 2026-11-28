"""Single-lane capture, directional crossing detection and operator preview."""
import hashlib
import io
import logging
import time
import os
import subprocess
import threading
from collections import Counter, deque
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from PIL import Image, ImageDraw

from . import store
from .vision import ROOT, plate_box, recognize

WIDTH, HEIGHT = 800, 450
FPS = 8
DEMO = ROOT / "examples/approach.mp4"


def encoded(image, fmt="JPEG"):
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


class Crossing:
    """One approaching vehicle in the central ROI, with a hysteresis band."""
    def __init__(self, line):
        self.line = line
        self.samples = deque(maxlen=12)
        self.armed = False
        self.posted = False
        self.missed = 0
        self.center = None

    def observe(self, frame, box):
        if box is None:
            self.missed += 1
            if self.missed >= 4:
                self.__init__(self.line)
            return None
        x, y, right, bottom = box
        center = ((right+x)//2, (bottom+y)//2)
        if self.center and (abs(center[0]-self.center[0]) > WIDTH*.12 or
                            abs(center[1]-self.center[1]) > HEIGHT*.18):
            self.__init__(self.line)
        self.center = center
        self.missed = 0
        if self.posted:
            return None
        if center[1] < self.line - 8:
            self.armed = True
        if not self.armed:
            return None
        crop = frame.crop(box)
        self.samples.append((recognize(crop), crop))
        if center[1] < self.line + 8:
            return None
        self.posted = True
        votes = Counter(pred["candidate"] for pred, _ in self.samples if pred["reason"] is None)
        winner, count = votes.most_common(1)[0] if votes else ("", 0)
        agreed = count >= 3 and count > len(self.samples) / 2
        eligible = [(p, img) for p, img in self.samples if not agreed or p["candidate"] == winner]
        pred, evidence = max(eligible, key=lambda item: item[0]["score"])
        result = dict(pred)
        if not agreed:
            result["reason"] = "Insufficient multi-frame agreement"
        return result, encoded(evidence, "PNG")


def source_options(mode):
    if mode == "demo":
        value = str(DEMO)
    else:
        value = os.environ.get("GATIVISION_FEED", "")
    if value.startswith(("rtsp://", "rtsps://")):
        return ["-rtsp_transport", "tcp", "-timeout", "5000000", "-i", value], str(uuid4()), True
    if value.startswith(("http://", "https://")):
        return ["-rw_timeout", "5000000", "-i", value], str(uuid4()), True
    if value.startswith("/dev/video"):
        return ["-f", "video4linux2", "-i", value], str(uuid4()), True
    path = Path(value)
    if not path.is_file():
        raise ValueError("Configure GATIVISION_FEED with a video file, RTSP camera or capture device.")
    with path.open("rb") as stream:
        identity = hashlib.file_digest(stream, "sha256").hexdigest()
    return ["-re", "-i", str(path.resolve())], identity, False


class Lane:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.thread = None
        self.sequence = 0
        self.picture = None
        self.last_frame = None
        self.status = {"state": "idle", "frames": 0, "passages": 0, "source": None}

    def snapshot(self):
        with self.lock:
            age = time.monotonic() - self.last_frame if self.last_frame is not None else None
            return {**self.status, "configured": bool(os.getenv("GATIVISION_FEED")),
                    "stalled": self.status["state"] in ("running", "starting") and age is not None and age > 5}

    def start(self, mode):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise store.Conflict("A capture is already active")
            options, identity, live = source_options(mode)
            # The demonstration clip uses a fixed calibration.
            fraction = 0.63 if mode == "demo" else float(os.getenv("GATIVISION_LINE", "0.63"))
            if not 0.15 <= fraction <= 0.85:
                raise ValueError("Set GATIVISION_LINE between 0.15 and 0.85.")
            command = ["ffmpeg", "-nostdin", "-loglevel", "error", *options, "-an", "-sn",
                       "-vf", f"fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2",
                       "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.last_frame = time.monotonic()
            self.process = process
            self.picture = None
            self.status = dict(state="starting", source=mode, session_id=str(uuid4()),
                               frames=0, passages=0, error=None)
            self.thread = threading.Thread(target=self.run, args=(process, identity, live, round(HEIGHT*fraction)), daemon=True)
            self.thread.start()
            return self.snapshot()

    def stop(self):
        with self.lock:
            process, thread = self.process, self.thread
            if process and process.poll() is None:
                self.status["state"] = "stopping"
                process.kill()
        if thread:
            thread.join(timeout=6)
        return self.snapshot()

    def run(self, process, identity, live, line):
        tracker = Crossing(line)
        number = 0
        error = None
        try:
            while True:
                raw = process.stdout.read(WIDTH * HEIGHT * 3)
                if len(raw) != WIDTH * HEIGHT * 3:
                    break
                number += 1
                frame = Image.frombytes("RGB", (WIDTH, HEIGHT), raw)
                margin = WIDTH // 8
                box = plate_box(frame.crop((margin, 0, WIDTH-margin, HEIGHT)))
                if box:
                    box = (box[0]+margin, box[1], box[2]+margin, box[3])
                observation = tracker.observe(frame, box)
                if observation:
                    result, image = observation
                    key = str(uuid5(NAMESPACE_URL, f"gativision/lane1/{identity}/{number}"))
                    store.record(key, "toll", image, result, source="video")
                draw = ImageDraw.Draw(frame)
                draw.line((margin, line, WIDTH-margin, line), fill="#ffbd58", width=2)
                if box:
                    draw.rectangle(box, outline="#64f6b5", width=2)
                picture = encoded(frame)
                with self.lock:
                    self.last_frame = time.monotonic()
                    self.picture = picture
                    self.sequence += 1
                    self.status.update(frames=number, state="running" if self.status["state"] != "stopping" else "stopping")
                    self.status["passages"] += int(observation is not None)
            if process.wait() != 0 or live or number == 0:
                error = "Feed ended unexpectedly. Check camera connectivity, input format and FFmpeg."
        except Exception:
            logging.getLogger(__name__).exception("Lane frame processing failed")
            error = "Capture or passage processing failed. Check the feed and the local database."
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()
            with self.lock:
                if self.status["state"] == "stopping":
                    self.status.update(state="stopped", error=None)
                else:
                    self.status.update(state="error" if error else "ended", error=error)
                self.process = None


lane = Lane()
