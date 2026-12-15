"""Bubble wrap clips: two still pictures of bubble wrap (drawn here, so no one
else's footage is used), popping sounds and the "Pause: Pop / Follow: Loud Pop"
text. Each clip gets the next colour from [bubble] colours, so posts differ.

  Shot 1 (0 to [bubble] intro seconds): a tilted sheet of bubble wrap on white,
          with the intro lines in the middle.
  Shot 2 (to the end): bubble wrap filling the screen, with the menu lines at
          the top left.
"""
import random
import subprocess
import wave
from pathlib import Path

from . import captions

W, H = captions.WIDTH, captions.HEIGHT
RATE = 44100

COLOURS = {
    "green": (60, 220, 90), "pink": (255, 105, 180), "blue": (60, 150, 255),
    "purple": (160, 90, 255), "orange": (255, 150, 40), "yellow": (255, 225, 50),
    "red": (240, 60, 70), "teal": (40, 210, 200), "clear": (215, 225, 235),
}

STYLES = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Intro,Arial Black,96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,9,0,5,60,60,0,1
Style: Menu,Arial Black,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,8,0,7,70,70,{menu_top},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def bubble_sheet(colour: tuple, size: tuple, seed: int, bubble: int = 120):
    """A flat sheet of bubble wrap: rows of shiny, slightly see-through bubbles."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    rng = random.Random(seed)
    w, h = size
    base = tuple(int(c * 0.72) for c in colour)
    img = Image.new("RGB", size, base)
    shade = Image.new("L", size, 0)
    shine = Image.new("L", size, 0)
    ds, dh = ImageDraw.Draw(shade), ImageDraw.Draw(shine)
    r = bubble // 2 - 6
    step_y = int(bubble * 0.87)
    for row, y in enumerate(range(-bubble, h + bubble, step_y)):
        offset = bubble // 2 if row % 2 else 0
        for x in range(-bubble + offset, w + bubble, bubble):
            if rng.random() < 0.04:  # a few already popped
                ds.ellipse((x - r, y - r // 3, x + r, y + r // 3), fill=40)
                continue
            for k in range(r, 0, -3):  # rounded: brighter towards the middle
                ds.ellipse((x - k, y - k, x + k, y + k), fill=int(90 + 120 * (1 - k / r)))
            dh.ellipse((x - r * 0.55, y - r * 0.6, x - r * 0.05, y - r * 0.2), fill=230)
            dh.arc((x - r, y - r, x + r, y + r), 200, 260, fill=160, width=6)
    shine = shine.filter(ImageFilter.GaussianBlur(5))
    shade = shade.filter(ImageFilter.GaussianBlur(3))
    a = np.asarray(img).astype(np.float32)
    s = np.asarray(shade).astype(np.float32)[..., None] / 255
    l = np.asarray(shine).astype(np.float32)[..., None] / 255
    lit = np.array([min(255, c * 1.35 + 30) for c in colour], np.float32)
    a = a * (1 - s) + lit * s
    a = a * (1 - l * 0.85) + 255 * l * 0.85
    noise = np.random.default_rng(seed).normal(0, 4, a.shape[:2])[..., None]
    return Image.fromarray(np.clip(a + noise, 0, 255).astype(np.uint8))


def intro_picture(colour: tuple, seed: int):
    """Shot 1: a sheet of bubble wrap lying tilted on a white table, with a shadow."""
    from PIL import Image, ImageFilter

    size = (900, 1150)
    sheet = bubble_sheet(colour, size, seed, bubble=95).rotate(
        -12, expand=True, resample=Image.BICUBIC)
    mask = Image.new("L", size, 255).rotate(-12, expand=True)
    bg = Image.new("RGB", (W, H), (246, 246, 246))
    shadow = Image.new("RGB", (W, H), (190, 190, 190))
    at = ((W - sheet.width) // 2, (H - sheet.height) // 2 + 120)
    shadow_mask = Image.new("L", (W, H), 0)
    shadow_mask.paste(mask, (at[0] + 30, at[1] + 40))
    bg.paste(shadow, (0, 0), shadow_mask.filter(ImageFilter.GaussianBlur(30)))
    bg.paste(sheet, at, mask)
    return bg


def pops(duration: float, out: Path, seed: int, every: float = 0.45) -> None:
    """Popping sounds (short bursts of noise), as a .wav."""
    import numpy as np

    rng = np.random.default_rng(seed)
    audio = np.zeros(int(duration * RATE), np.float32)
    t = 0.25
    while t < duration - 0.2:
        n = int(RATE * rng.uniform(0.04, 0.09))
        env = np.exp(-np.linspace(0, rng.uniform(6, 10), n))
        burst = rng.normal(0, 1, n) * env
        burst += np.sin(np.linspace(0, rng.uniform(60, 140), n)) * env * 0.6  # body of the pop
        start = int(t * RATE)
        audio[start:start + n] += burst[: len(audio) - start] * rng.uniform(0.35, 0.9)
        t += rng.uniform(every * 0.5, every * 1.5)
    audio = audio / max(1e-6, np.abs(audio).max()) * 0.9
    with wave.open(str(out), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((audio * 32767).astype("<i2").tobytes())


def _ass(settings: dict, intro: float, duration: float) -> str:
    t = captions._time
    intro_lines = settings.get("intro_text", ["No way this works", "Pop the bubble wrap"])
    menu = settings.get("menu_text", ["Pause: Pop", "Follow: Loud Pop", "Share: Weird Pop", "Comment: Big Pop"])
    # Platforms cover the very top with their own buttons, so the menu starts lower.
    lines = [STYLES.format(w=W, h=H, menu_top=int(H * 0.14))]
    lines.append(f"Dialogue: 0,{t(0)},{t(intro)},Intro,,0,0,0,,"
                 + r"\N".join(captions._escape(s) for s in intro_lines))
    lines.append(f"Dialogue: 0,{t(intro)},{t(duration)},Menu,,0,0,0,,"
                 + r"\N".join(captions._escape(s) for s in menu))
    return "\n".join(lines) + "\n"


def render(clip: dict, project) -> Path:
    settings = project.section("bubble")
    out_dir = project.clips_dir
    name = clip["id"]
    colour = COLOURS.get(clip["colour"], COLOURS["green"])
    duration = float(settings.get("seconds", 12.75))
    intro = float(settings.get("intro_seconds", 3.3))
    seed = int(clip["id"][4:] or 0)

    intro_picture(colour, seed).save(out_dir / f"{name}-1.png")
    bubble_sheet(colour, (W, H), seed + 1000).save(out_dir / f"{name}-2.png")
    pops(duration, out_dir / f"{name}.wav", seed)
    (out_dir / f"{name}.ass").write_text(_ass(settings, intro, duration), encoding="utf-8")
    out = out_dir / f"{name}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-loop", "1", "-t", f"{intro}", "-i", f"{name}-1.png",
        "-loop", "1", "-t", f"{duration - intro}", "-i", f"{name}-2.png",
        "-i", f"{name}.wav",
        "-filter_complex",
        f"[0:v][1:v]concat=n=2:v=1:a=0,fps=30,format=yuv420p,ass={name}.ass[v]",
        "-map", "[v]", "-map", "2:a", "-t", f"{duration}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-tune", "stillimage",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out.name,
    ], check=True, cwd=out_dir)
    clip["file"] = str(out)
    return out


def make(project) -> None:
    """Add [bubble] count new bubble wrap clips, each in the next colour."""
    from . import post

    settings = project.section("bubble")
    clips = project.load_clips()
    colours = [c for c in settings.get("colours", list(COLOURS)) if c in COLOURS] or ["green"]
    for _ in range(int(settings.get("count", 6))):
        clip = {
            "id": f"clip{len(clips) + 1:03d}", "status": "pending", "kind": "bubble",
            "colour": colours[len(clips) % len(colours)], "found_by": "drawn", "stream_at": 0,
            "source": "bubble", "start": 0.0, "end": float(settings.get("seconds", 12.75)),
            "hook": settings.get("title", "Pop the bubble wrap"),
        }
        clip["caption"] = post.default_caption({**clip, "hook": clip["hook"]}, project)
        print(f"  {clip['id']}: {clip['colour']} bubble wrap")
        render(clip, project)
        clips.append(clip)
        project.save_clips(clips)
    print(f"Done. {len(clips)} clips in {project.clips_dir}. Next: review")
