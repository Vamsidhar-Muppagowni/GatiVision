"""Render a repeatable two-passage fixture for the real video decoder."""
import subprocess
from PIL import Image, ImageDraw
from .vision import ROOT
from .lane import DEMO, WIDTH, HEIGHT, FPS


def render():
    plate = Image.open(ROOT / "examples/demo.png").convert("RGB")
    unreadable = plate.copy()
    ImageDraw.Draw(unreadable).rectangle((75, 6, 184, 42), fill="#aaa")
    args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
            "-crf", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(DEMO)]
    process = subprocess.Popen(args, stdin=subprocess.PIPE)
    for number in range(88):
        t = number % 44
        frame = Image.new("RGB", (WIDTH, HEIGHT), "#383f44")
        draw = ImageDraw.Draw(frame)
        for x, end in [(265, 50), (535, 750)]:
            draw.line((x, 0, end, HEIGHT), fill="#ad9a57", width=5)
        if 4 <= t < 37:
            y = 133 + (t-4)*7
            color = "#285565" if number < 44 else "#844c41"
            draw.rounded_rectangle((202, y-89, 598, y+56), radius=24, fill=color, outline="#18272d", width=4)
            draw.polygon([(239,y-50),(263,y-83),(538,y-83),(566,y-50)],fill="#22353e")
            for x in (220,550):
                draw.rounded_rectangle((x,y-32,x+30,y-22),radius=4,fill="#c0ae88")
            frame.paste(plate if number < 44 else unreadable, (236, y-10))
        process.stdin.write(frame.tobytes())
    process.stdin.close()
    if process.wait():
        raise RuntimeError("Video encoding failed")


if __name__ == "__main__":
    render()
