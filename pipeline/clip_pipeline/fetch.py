"""Get the stream footage: from the campaign's footage folder, or a Twitch VOD,
or record a TikTok LIVE into the footage folder while it happens.

Campaigns only pay for clips from set parts of a stream, so each stream has
an allowed window (start_at / end_at). Moments are only looked for inside it.
"""
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

SAFETY_MARGIN = 5.0  # seconds kept clear of the edges of a downloaded window
VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".ts", ".flv"}


@dataclass
class Footage:
    video: Path
    start: float  # allowed window inside this file, in seconds
    end: float    # 0 means to the end of the file
    offset: float  # where this file starts in the original stream
    streamer: str = ""


def seconds(value) -> float:
    """Accept 9720, "9720" or "02:42:00"."""
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    total = 0.0
    for part in str(value).strip().split(":"):
        total = total * 60 + float(part)
    return total


def streams(project) -> list[dict]:
    source = project.section("source")
    return source.get("streams") or [source]


def fetch(project) -> list[Footage]:
    found = []
    for stream in streams(project):
        folder = (stream.get("footage_folder") or "").strip()
        url = (stream.get("vod_url") or "").strip()
        start, end = seconds(stream.get("start_at")), seconds(stream.get("end_at"))
        if end and end <= start:
            raise SystemExit(f"end_at must be after start_at ({stream}).")

        if folder:
            path = Path(folder).expanduser()
            if not path.is_absolute():
                path = project.root / path  # relative to the settings file
            files = [path] if path.is_file() else sorted(
                p for p in path.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES
            )
            if not files:
                raise SystemExit(f"No video files found in {folder}")
            found += [Footage(f, start, end, 0.0, stream.get("streamer", "")) for f in files]
        elif url:
            # Only the allowed window is downloaded. Without re-encoding the cut lands
            # on the nearest keyframe (a second or two off), so keep a small margin.
            video = download_vod(url, project.source_dir, start, end)
            margin = SAFETY_MARGIN if (start or end) else 0.0
            inner_end = (end - start - margin) if end else 0.0
            found.append(Footage(video, margin, inner_end, start, stream.get("streamer", "")))
        else:
            raise SystemExit("Each stream needs a footage_folder or a vod_url.")
    return found


def download_vod(url: str, out_dir: Path, start: float, end: float) -> Path:
    import yt_dlp
    from yt_dlp.utils import download_range_func

    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is not installed (see SETUP.md).")

    suffix = f"-{int(start)}-{int(end)}" if (start or end) else ""
    options = {
        # 1080p is plenty for 9:16 output and keeps files smaller. "res" sorts by
        # the shorter side, so a vertical 1080x1920 video counts as 1080p too.
        "format": "bv*+ba/b",
        "format_sort": ["res:1080"],
        "outtmpl": str(out_dir / f"%(id)s{suffix}.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "concurrent_fragment_downloads": 8,
    }
    if start or end:
        options["download_ranges"] = download_range_func(
            None, [(start, end or float("inf"))]
        )
        # No force_keyframes_at_cuts: that re-encodes the whole range (hours).
        # Stream-copying is fast; the margin above covers the keyframe drift.

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not path.exists():
        raise SystemExit(f"Download finished but {path} is missing.")
    return path


def record_live(url: str, out_dir: Path, poll_seconds: int = 120) -> None:
    """Wait for the streamer to go live, record the whole LIVE, then wait for
    the next one. Runs until stopped (Ctrl+C). Each LIVE becomes its own file
    in out_dir; a file only gets its real name (not .part) once the LIVE ends,
    so `make` never reads a recording that is still running."""
    import yt_dlp

    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is not installed (see SETUP.md).")
    out_dir.mkdir(parents=True, exist_ok=True)
    options = {
        "format": "bv*+ba/b",
        "format_sort": ["res:1080"],
        # epoch = when the LIVE was found, so every LIVE gets a new file.
        "outtmpl": str(out_dir / "live-%(epoch>%Y%m%d-%H%M)s.%(ext)s"),
        "noplaylist": True,
        # Not live yet: check again every poll_seconds instead of failing.
        "wait_for_video": (poll_seconds, poll_seconds),
    }
    while True:
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.download([url])
            print("LIVE ended. Waiting for the next one ...")
        except yt_dlp.utils.DownloadError as error:
            # A dropped connection mid-LIVE: start a new file and carry on.
            print(f"Recording stopped ({error}). Trying again in {poll_seconds}s ...")
        time.sleep(poll_seconds)
