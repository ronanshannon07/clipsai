"""Get the stream footage: from the campaign's footage folder, or a Twitch VOD."""
import shutil
from pathlib import Path

VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".ts"}


def fetch(project) -> list[Path]:
    source = project.section("source")
    folder = (source.get("footage_folder") or "").strip()
    url = (source.get("vod_url") or "").strip()

    if folder:
        files = sorted(
            p for p in Path(folder).expanduser().iterdir()
            if p.suffix.lower() in VIDEO_SUFFIXES
        )
        if not files:
            raise SystemExit(f"No video files found in {folder}")
        return files

    if url:
        return [download_vod(url, project.source_dir, source)]

    raise SystemExit("Set footage_folder or vod_url in the [source] settings.")


def download_vod(url: str, out_dir: Path, source: dict) -> Path:
    import yt_dlp
    from yt_dlp.utils import download_range_func

    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is not installed (see SETUP.md).")

    options = {
        # 1080p is plenty for 9:16 output and keeps files smaller.
        "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
        "outtmpl": str(out_dir / "%(id)s.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "concurrent_fragment_downloads": 8,
    }
    start = float(source.get("start_at") or 0)
    end = float(source.get("end_at") or 0)
    if start or end:
        options["download_ranges"] = download_range_func(
            None, [(start, end or float("inf"))]
        )
        options["force_keyframes_at_cuts"] = True

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if not path.exists():
        raise SystemExit(f"Download finished but {path} is missing.")
    return path
