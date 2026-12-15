"""Find the hype moments in a stream.

Gameplay streams don't have neat talking segments, so the main signal is
loudness: when the streamer screams, laughs or the room goes off, the audio
jumps well above its normal level. We measure loudness every second, compare
it with the surrounding few minutes, and keep the biggest jumps.
ClipsAI can add talking segments on top when `use_clipsai` is on.
"""
import re
import statistics
import subprocess
from pathlib import Path

LINE = re.compile(r"t:\s*([\d.]+).*?M:\s*(-?[\d.]+|-inf)")


def loudness_per_second(video: Path, start: float = 0, end: float = 0) -> list[float]:
    cmd = ["ffmpeg", "-nostats", "-hide_banner"]
    if start:
        cmd += ["-ss", str(start)]
    if end:
        cmd += ["-to", str(end)]
    cmd += ["-i", str(video), "-vn", "-af", "ebur128=framelog=info", "-f", "null", "-"]
    proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True)
    seconds: dict[int, float] = {}
    for line in proc.stderr:
        match = LINE.search(line)
        if not match:
            continue
        t = int(float(match.group(1)))
        value = -70.0 if match.group(2) == "-inf" else float(match.group(2))
        seconds[t] = max(seconds.get(t, -70.0), value)
    proc.wait()
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg could not read the audio of {video}")
    length = max(seconds) + 1 if seconds else 0
    return [seconds.get(i, -70.0) for i in range(length)]


def excitement(levels: list[float], baseline_window: int = 300, smooth: int = 3) -> list[float]:
    """How much louder each second is than the stream's normal level nearby."""
    if not levels:
        return []
    # Median of the surrounding minutes, sampled every 10s to stay fast.
    step = 10
    anchors = []
    for centre in range(0, len(levels), step):
        lo = max(0, centre - baseline_window // 2)
        hi = min(len(levels), centre + baseline_window // 2)
        anchors.append(statistics.median(levels[lo:hi]))
    jump = [levels[i] - anchors[min(i // step, len(anchors) - 1)] for i in range(len(levels))]
    # Average over a few seconds so one bang doesn't beat a sustained reaction.
    out = []
    for i in range(len(jump)):
        window = jump[max(0, i - smooth + 1): i + 1]
        out.append(sum(window) / len(window))
    return out


def pick_moments(score: list[float], find: dict, offset: float = 0) -> list[dict]:
    lead_in = float(find.get("lead_in", 18))
    follow = float(find.get("follow_through", 8))
    min_len = float(find.get("min_length", 20))
    max_len = float(find.get("max_length", 45))
    limit = int(find.get("max_clips", 15))

    order = sorted(range(len(score)), key=lambda i: score[i], reverse=True)
    taken: list[tuple[float, float]] = []
    moments = []
    for peak in order:
        if len(moments) >= limit or score[peak] <= 3:  # under 3 LU is not a reaction
            break
        start = max(0.0, peak - lead_in)
        end = min(len(score), peak + follow)
        if end - start < min_len:
            end = min(len(score), start + min_len)
        end = min(end, start + max_len)
        if any(start < b and end > a for a, b in taken):
            continue
        taken.append((start, end))
        moments.append({
            "start": round(start + offset, 2),
            "end": round(end + offset, 2),
            "peak": round(peak + offset, 2),
            "score": round(score[peak], 2),
            "found_by": "loudness",
        })
    return moments


def clipsai_moments(video: Path, find: dict) -> list[dict]:
    from clipsai import ClipFinder, Transcriber

    transcription = Transcriber().transcribe(audio_file_path=str(video))
    clips = ClipFinder(
        min_clip_duration=int(find.get("min_length", 20)),
        max_clip_duration=int(find.get("max_length", 45)),
    ).find_clips(transcription=transcription)
    return [
        {
            "start": round(c.start_time, 2),
            "end": round(c.end_time, 2),
            "peak": round(c.start_time, 2),
            "score": 0,
            "found_by": "clipsai",
        }
        for c in clips
    ]


def picked_moments(footage, project) -> list[dict]:
    """Moments listed by hand in [find] picks_file (for footage where the right
    moment depends on what's on screen, not on loudness). The file holds
    [[pick]] entries: file (name of the footage file), start, end, text (the
    on-screen line), caption (post text) and optional tags."""
    import tomllib

    path = Path(project.section("find")["picks_file"])
    if not path.is_absolute():
        path = project.root / path
    picks = tomllib.loads(path.read_text(encoding="utf-8")).get("pick", [])
    moments = []
    for p in picks:
        if Path(p["file"]).name != footage.video.name:
            continue
        moments.append({
            "start": float(p["start"]), "end": float(p["end"]), "peak": None, "score": 0,
            "found_by": "picked", "hook": p.get("text", ""), "post_text": p.get("caption", ""),
            "extra_tags": p.get("tags", []), "type": p.get("type", ""),
            "source": str(footage.video), "stream_at": float(p["start"]),
        })
    return moments


def find_moments(footage, project) -> list[dict]:
    """Moments inside the allowed window of one piece of footage."""
    find = project.section("find")
    if find.get("picks_file"):
        return picked_moments(footage, project)
    levels = loudness_per_second(footage.video, footage.start, footage.end)
    moments = pick_moments(excitement(levels), find, offset=footage.start)
    if find.get("use_clipsai"):
        taken = [(m["start"], m["end"]) for m in moments]
        for extra in clipsai_moments(footage.video, find):
            inside = extra["start"] >= footage.start and (
                not footage.end or extra["end"] <= footage.end)
            if inside and not any(extra["start"] < b and extra["end"] > a for a, b in taken):
                moments.append(extra)
    for m in moments:
        m["source"] = str(footage.video)
        m["stream_at"] = round(m["start"] + footage.offset, 2)
    return sorted(moments, key=lambda m: m["score"], reverse=True)
