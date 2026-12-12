"""Cut a moment out of the stream and turn it into a 9:16 clip with captions."""
import subprocess
from pathlib import Path

from . import captions

W, H = captions.WIDTH, captions.HEIGHT
FACECAM_H = 640  # top part of the "split" layout


def _crop(box: dict) -> str:
    return (f"crop=iw*{box['w']}:ih*{box['h']}:iw*{box['x']}:ih*{box['y']}")


def layout_filter(layout: dict) -> tuple[str, int]:
    """ffmpeg filter graph for the chosen layout, and where captions go."""
    style = layout.get("style", "blur")
    if style == "split":
        face, game = layout["facecam"], layout["gameplay"]
        graph = (
            f"[0:v]split[f][g];"
            f"[f]{_crop(face)},scale={W}:{FACECAM_H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{FACECAM_H},setsar=1[top];"
            f"[g]{_crop(game)},scale={W}:{H - FACECAM_H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H - FACECAM_H},setsar=1[bottom];"
            f"[top][bottom]vstack[base]"
        )
        return graph, FACECAM_H + 120
    if style == "blur":
        graph = (
            f"[0:v]split[a][b];"
            f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"boxblur=24:3,eq=brightness=-0.08[bg];"
            f"[b]crop=iw*0.82:ih,scale={W}:-2,setsar=1[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2-60[base]"
        )
        return graph, int(H * 0.73)
    raise SystemExit(f'Unknown layout style "{style}". Use "split" or "blur".')


def render(clip: dict, project) -> Path:
    """(Re)build clip["file"] from its source, times, words and hook text."""
    out_dir = project.clips_dir
    name = clip["id"]
    duration = clip["end"] - clip["start"]
    graph, caption_y = layout_filter(project.section("layout"))

    cap_settings = project.section("captions")
    if cap_settings.get("enabled", True):
        ass = captions.build_ass(clip.get("words", []), clip.get("hook", ""),
                                 caption_y, cap_settings, duration)
        (out_dir / f"{name}.ass").write_text(ass, encoding="utf-8")
        # Relative name, run from out_dir: avoids path escaping (e.g. C:\ on Windows).
        graph += f";[base]ass={name}.ass[v]"
    else:
        graph += ";[base]null[v]"

    out = out_dir / f"{name}.mp4"
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", str(clip["start"]), "-t", str(duration), "-i", str(Path(clip["source"]).resolve()),
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", "30", "-c:a", "aac", "-b:a", "160k", "-af", "loudnorm=I=-14:TP=-1.5",
        "-movflags", "+faststart", out.name,
    ]
    subprocess.run(cmd, check=True, cwd=out_dir)
    clip["file"] = str(out)
    return out


def grid_frame(video: Path, at: float, out: Path) -> Path:
    """Save one frame with a 10% grid, to read facecam/gameplay positions off."""
    lines = ",".join(
        f"drawbox=x=iw*{i/10}:y=0:w=2:h=ih:color=yellow@0.8:t=fill,"
        f"drawbox=x=0:y=ih*{i/10}:w=iw:h=2:color=yellow@0.8:t=fill,"
        f"drawtext=text='{i/10:.1f}':x=w*{i/10}+4:y=4:fontsize=24:fontcolor=yellow,"
        f"drawtext=text='{i/10:.1f}':x=4:y=h*{i/10}+4:fontsize=24:fontcolor=yellow"
        for i in range(1, 10)
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(at), "-i", str(video),
         "-frames:v", "1", "-vf", lines, str(out)],
        check=True,
    )
    return out
