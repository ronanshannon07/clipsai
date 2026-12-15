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
    if style == "fill":
        # Footage that is already vertical (a TikTok LIVE): fill the frame.
        graph = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H},setsar=1[base]")
        return graph, int(H * 0.68)
    raise SystemExit(f'Unknown layout style "{style}". Use "split", "blur" or "fill".')


def cold_open(clip: dict, find: dict) -> tuple[str, float]:
    """Filters that put the first [find] cold_open seconds of the peak reaction
    at the very start, before the build-up, so viewers see the payoff before
    they can swipe away. Returns ("", 0) when it is off or there is no peak."""
    preview = float(find.get("cold_open", 0) or 0)
    peak = clip.get("peak")
    duration = clip["end"] - clip["start"]
    if preview <= 0 or peak is None:
        return "", 0.0
    at = min(max(0.0, peak - clip["start"] - 0.3), max(0.0, duration - preview))
    preview = min(preview, duration - at)
    graph = (
        f"[0:v]split[pv0][mv0];[0:a]asplit[pa0][ma0];"
        f"[pv0]trim={at}:{at + preview},setpts=PTS-STARTPTS[pv];"
        f"[pa0]atrim={at}:{at + preview},asetpts=PTS-STARTPTS[pa];"
        f"[mv0]trim=0:{duration},setpts=PTS-STARTPTS[mv];"
        f"[ma0]atrim=0:{duration},asetpts=PTS-STARTPTS[ma];"
        f"[pv][pa][mv][ma]concat=n=2:v=1:a=1[src][srca];"
    )
    return graph, preview


def fonts_option(settings: dict, out_dir: Path) -> str:
    """[captions] fonts_dir: font files (e.g. a campaign's required font) that
    aren't installed. They're copied next to the clips so ffmpeg finds them
    by a relative path."""
    import shutil

    folder = (settings.get("fonts_dir") or "").strip()
    if not folder:
        return ""
    target = out_dir / "fonts"
    target.mkdir(exist_ok=True)
    for f in Path(folder).expanduser().glob("*.[ot]tf"):
        if not (target / f.name).exists():
            shutil.copy2(f, target / f.name)
    return ":fontsdir=fonts"


def render(clip: dict, project) -> Path:
    """(Re)build clip["file"] from its source, times, words and hook text."""
    if clip.get("kind") == "story":
        from . import stories
        return stories.render(clip, project)
    if clip.get("kind") == "bubble":
        from . import bubblewrap
        return bubblewrap.render(clip, project)
    out_dir = project.clips_dir
    name = clip["id"]
    duration = clip["end"] - clip["start"]
    graph, caption_y = layout_filter(project.section("layout"))
    opener, preview = cold_open(clip, project.section("find"))
    audio = "0:a?"
    if opener:
        graph = opener + graph.replace("[0:v]", "[src]", 1)
        audio = "[a]"
        graph += ";[srca]loudnorm=I=-14:TP=-1.5[a]"

    cap_settings = project.section("captions")
    if cap_settings.get("enabled", True):
        # Words keep their times in the build-up, which now starts after the preview.
        words = [{**w, "start": w["start"] + preview, "end": w["end"] + preview}
                 for w in clip.get("words", [])]
        ass = captions.build_ass(words, clip.get("hook", ""),
                                 caption_y, cap_settings, duration + preview)
        (out_dir / f"{name}.ass").write_text(ass, encoding="utf-8")
        # Relative name, run from out_dir: avoids path escaping (e.g. C:\ on Windows).
        graph += f";[base]ass={name}.ass{fonts_option(cap_settings, out_dir)}[v]"
    else:
        graph += ";[base]null[v]"

    out = out_dir / f"{name}.mp4"
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", str(clip["start"]), "-t", str(duration), "-i", str(Path(clip["source"]).resolve()),
        "-filter_complex", graph, "-map", "[v]", "-map", audio,
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", "30", "-c:a", "aac", "-b:a", "160k",
    ]
    if not opener:
        cmd += ["-af", "loudnorm=I=-14:TP=-1.5"]
    cmd += ["-movflags", "+faststart", out.name]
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
