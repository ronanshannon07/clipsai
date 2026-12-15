"""Story clips: a Reddit-style story read by a narrator voice, with big
word-by-word captions over gameplay (e.g. Minecraft parkour).

Each day gets [story] per_day clips, in this order:
  Part 1 of story A, Part 2 of story A, Part 1 of story B (no Part 2: the
  "where's part 2?" comments help the post get shown to more people).

Stories come from Reddit (public top posts of the [story] subreddits) and,
when Reddit has nothing usable, from .txt files in [story] folder (first
line = title, the rest = the story).
"""
import asyncio
import random
import re
import subprocess
from pathlib import Path

import requests

from . import captions, fetch

USER_AGENT = "windows:clip-pipeline:1.0 (personal story reader)"
WORDS_PER_PART = 170  # about 55-65 seconds at the default voice speed

# Reddit shorthand the narrator would otherwise spell out letter by letter.
SPOKEN = {
    "aita": "am I the jerk", "wibta": "would I be the jerk", "tifu": "today I messed up",
    "aitah": "am I the jerk", "nta": "not the jerk", "yta": "you're the jerk",
    "bf": "boyfriend", "gf": "girlfriend", "mil": "mother in law", "fil": "father in law",
    "sil": "sister in law", "bil": "brother in law", "dh": "my husband", "dw": "my wife",
    "tl;dr": "", "tldr": "", "lol": "", "idk": "I don't know", "imo": "", "btw": "",
}
# Swearing is softened in what the narrator says (captions follow the narration).
SOFTER = {"fuck": "frick", "fucking": "freaking", "fucked": "messed", "fuckin": "freaking",
          "shit": "crap", "shitty": "crappy", "bullshit": "nonsense", "bitch": "jerk",
          "asshole": "jerk", "assholes": "jerks", "damn": "dang", "goddamn": "dang"}


# ---------------------------------------------------------------- finding stories

def _clean(text: str) -> str:
    """Story text as the narrator should read it."""
    # Cut "Edit:"/"Update:"/"TL;DR" tails, links and markdown.
    text = re.split(r"\n\s*(?:\*+)?(?:edit|update|tl;?dr)\b", text, flags=re.I)[0]
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#>~`]+", "", text)
    # "(28F)", "my (34M) husband", "F27" -> dropped: they sound awful read aloud.
    text = re.sub(r"\(?\b\d{1,2}\s?[MFmf]\b\)?|\(?\b[MFmf]\s?\d{1,2}\b\)?", "", text)
    text = text.replace("&amp;", "and").replace("&gt;", "").replace("&lt;", "")

    def word(m):
        raw = m.group(0)
        key = raw.lower()
        new = SPOKEN.get(key, SOFTER.get(key))
        if new is None:
            return raw
        return new[:1].upper() + new[1:] if raw[:1].isupper() and new else new

    text = re.sub(r"[A-Za-z;]+", word, text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([,.!?])", r"\1", text)


def _usable(title: str, text: str, settings: dict) -> bool:
    words = (title + " " + text).split()
    fake = [{"text": w} for w in words]
    # Slurs or leftover swearing mean the story is skipped, like stream clips.
    return not captions.blocked_words(fake, {**settings, "profanity": "drop"})


def from_reddit(settings: dict, min_words: int, max_words: int) -> list[dict]:
    found = []
    for sub in settings.get("subreddits", ["AmItheAsshole", "tifu", "pettyrevenge"]):
        try:
            response = requests.get(
                f"https://www.reddit.com/r/{sub}/top.json",
                params={"t": settings.get("reddit_period", "month"), "limit": 100},
                headers={"User-Agent": USER_AGENT}, timeout=30)
            response.raise_for_status()
            posts = [c["data"] for c in response.json()["data"]["children"]]
        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"  Reddit r/{sub}: couldn't read it ({e})")
            continue
        for p in posts:
            if p.get("over_18") or p.get("stickied") or not p.get("is_self"):
                continue
            body = p.get("selftext", "")
            if body.strip() in ("", "[removed]", "[deleted]"):
                continue
            title, text = _clean(p.get("title", "")), _clean(body)
            if not (min_words <= len(text.split()) <= max_words) or not _usable(title, text, settings):
                continue
            found.append({"story_id": f"reddit:{p['id']}", "title": title, "text": text,
                          "found_by": f"r/{sub}", "score": p.get("score", 0)})
    return sorted(found, key=lambda s: s["score"], reverse=True)


def from_folder(project, settings: dict, min_words: int, max_words: int) -> list[dict]:
    folder = Path(settings.get("folder", "stories"))
    if not folder.is_absolute():
        folder = project.root / folder
    found = []
    for path in sorted(folder.glob("*.txt")) if folder.exists() else []:
        title, _, body = path.read_text(encoding="utf-8").strip().partition("\n")
        title, text = _clean(title), _clean(body)
        if min_words <= len(text.split()) <= max_words and _usable(title, text, settings):
            found.append({"story_id": f"file:{path.name}", "title": title, "text": text,
                          "found_by": "written"})
    return found


def split_parts(text: str, words_per_part: int, parts: int) -> list[str]:
    """Cut the story at sentence ends, closest to every words_per_part words."""
    sentences = re.findall(r"[^.!?]+[.!?]+[\"')\]]*|[^.!?]+$", text)
    out, current = [], []
    for s in sentences:
        current.append(s.strip())
        if len(out) < parts - 1 and len(" ".join(current).split()) >= words_per_part:
            out.append(" ".join(current))
            current = []
    if current:
        out.append(" ".join(current))
    return out[:parts]


# ---------------------------------------------------------------- voice

def narrate(text: str, out: Path, settings: dict, rate: str | None = None) -> list[dict]:
    """Read text aloud into out (mp3). Returns the spoken words with times."""
    import edge_tts

    async def run():
        words = []
        talk = edge_tts.Communicate(
            text, settings.get("voice", "en-US-AndrewMultilingualNeural"),
            rate=rate or settings.get("voice_rate", "+0%"), boundary="WordBoundary")
        with open(out, "wb") as f:
            async for chunk in talk.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = chunk["offset"] / 1e7  # 100-nanosecond ticks
                    words.append({"text": chunk["text"], "start": round(start, 2),
                                  "end": round(start + chunk["duration"] / 1e7, 2)})
        return words

    return asyncio.run(run())


def _length(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True)
    return float(result.stdout.strip() or 0)


# ---------------------------------------------------------------- background

def backgrounds(project) -> list[Path]:
    """Gameplay videos to play under the story: [story] background_folder, or
    [story] background_urls downloaded once (yt-dlp) into the work folder."""
    settings = project.section("story")
    folder = (settings.get("background_folder") or "").strip()
    if folder:
        path = Path(folder).expanduser()
        if not path.is_absolute():
            path = project.root / path
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in fetch.VIDEO_SUFFIXES)
        if files:
            return files
    out_dir = project.work / "background"
    out_dir.mkdir(exist_ok=True)
    files = []
    for url in settings.get("background_urls", []):
        done = sorted(out_dir.glob(f"{_url_key(url)}*.mp4"))
        if done:
            files.append(done[0])
            continue
        print(f"  downloading background {url} ...")
        video = fetch.download_vod(url, out_dir, 0, 0)
        files.append(video.rename(out_dir / f"{_url_key(url)}.mp4"))
    if not files:
        raise SystemExit("Add gameplay videos: [story] background_folder or background_urls.")
    return files


def _url_key(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", url.split("//")[-1])[-40:].strip("-")


# ---------------------------------------------------------------- clips

def _part_text(story: dict, part: int, of: int, piece: str, settings: dict) -> str:
    follow = settings.get("part2_line", "Follow for part 2.")
    if part == 1:
        title = story["title"] if story["title"][-1:] in ".!?" else story["title"] + "."
        return f"{title} {piece}" + (f" {follow}" if of > 1 or story.get("tease") else "")
    return f"Part {part}. {piece}"


def _rate(text: str) -> int:
    return int(text.strip().rstrip("%") or 0)


def fit_length(clip: dict, audio: Path, settings: dict) -> None:
    """Read slower or faster (within [story] max_speed_change percent) so the
    clip lands between [story] min_seconds and max_seconds. TikTok pays
    creators only for videos over a minute, so the default is 61-70s."""
    low = float(settings.get("min_seconds", 61))
    high = float(settings.get("max_seconds", 70))
    limit = int(settings.get("max_speed_change", 12))
    length = _length(audio) + 0.6
    clip["fitted"] = True
    if low <= length <= high:
        return
    target = low + 1 if length < low else high - 1
    base = _rate(settings.get("voice_rate", "+0%"))
    change = max(-limit, min(limit, round((length / target - 1) * 100)))
    clip["words"] = narrate(clip["narration"], audio, settings, rate=f"{base + change:+d}%")
    clip["voice_rate"] = f"{base + change:+d}%"


def build(clip: dict, project) -> None:
    """Make the narration (once) for a story clip and set its words and length."""
    settings = project.section("story")
    audio = project.clips_dir / f"{clip['id']}.mp3"
    if not audio.exists() or not clip.get("words"):
        clip["words"] = narrate(clip["narration"], audio, settings)
    if not clip.get("fitted"):
        fit_length(clip, audio, settings)
    clip["audio"] = str(audio)
    clip["start"], clip["end"] = 0.0, round(_length(audio) + 0.6, 2)
    if clip["part"] == 1:
        # Show the title card while the title is read out.
        title_words = len(clip["title"].split())
        spoken = clip["words"][:title_words]
        clip["hook_seconds"] = round(spoken[-1]["end"] + 0.3, 2) if spoken else 3.0


def render(clip: dict, project) -> Path:
    """(Re)build a story clip: gameplay + narration + captions + title card."""
    settings = project.section("story")
    if not clip.get("fitted"):
        build(clip, project)  # clips made before the length fitting existed
    cap = {**project.section("captions"), "hook_seconds": clip.get("hook_seconds", 3.5)}
    duration = clip["end"] - clip["start"]
    background = Path(clip["background"])
    # Same random spot in the gameplay every time this clip is rebuilt.
    spare = max(0.0, _length(background) - duration - 1)
    at = random.Random(clip["id"] + clip["story_id"]).uniform(0, spare)

    name = clip["id"]
    out_dir = project.clips_dir
    caption_y = int(captions.HEIGHT * float(settings.get("caption_height", 0.5)))
    ass = captions.build_ass(clip["words"], clip.get("hook", ""), caption_y, cap, duration)
    (out_dir / f"{name}.ass").write_text(ass, encoding="utf-8")
    graph = (f"[0:v]scale={captions.WIDTH}:{captions.HEIGHT}:force_original_aspect_ratio=increase,"
             f"crop={captions.WIDTH}:{captions.HEIGHT},setsar=1,ass={name}.ass[v];"
             f"[1:a]apad,loudnorm=I=-14:TP=-1.5[a]")
    out = out_dir / f"{name}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", f"{at:.2f}", "-i", str(background.resolve()), "-i", Path(clip["audio"]).name,
        "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p",
        "-r", "30", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out.name,
    ], check=True, cwd=out_dir)
    clip["file"] = str(out)
    return out


def make(project) -> None:
    """Add [story] days days of story clips (per day: A part 1, A part 2, B part 1)."""
    from . import post

    settings = project.section("story")
    clips = project.load_clips()
    used = {c["story_id"] for c in clips if c.get("story_id")}
    per_part = int(settings.get("words_per_part", WORDS_PER_PART))
    # Two-part stories: long enough for a cliffhanger, short enough for 2 parts.
    two_part_range = (int(per_part * 1.5), int(per_part * 2.6))
    teaser_min = int(per_part * 1.6)

    pool = []
    if settings.get("use_reddit", True):
        pool += from_reddit(settings, two_part_range[0], 1500)
    pool += from_folder(project, settings, two_part_range[0], 1500)
    pool = [s for s in pool if s["story_id"] not in used]
    if not pool:
        raise SystemExit("No new stories found (Reddit and the stories folder are used up).")

    days = int(settings.get("days", 3))
    gameplay = backgrounds(project)
    made = 0
    for day in range(days):
        two_part = next((s for s in pool if s["story_id"] not in used
                         and two_part_range[0] <= len(s["text"].split()) <= two_part_range[1]), None)
        if two_part:
            used.add(two_part["story_id"])
        teaser = next((s for s in pool if s["story_id"] not in used
                       and len(s["text"].split()) >= teaser_min), None)
        if teaser:
            used.add(teaser["story_id"])
        plan = []
        if two_part:
            pieces = split_parts(two_part["text"], len(two_part["text"].split()) // 2, 2)
            plan += [(two_part, i + 1, len(pieces), p) for i, p in enumerate(pieces)]
        if teaser:
            plan.append(({**teaser, "tease": True}, 1, 1, split_parts(teaser["text"], per_part, 2)[0]))
        if not plan:
            print(f"  ran out of stories after {day} day(s)")
            break
        for story, part, of, piece in plan:
            clip = {
                "id": f"clip{len(clips) + 1:03d}", "status": "pending", "kind": "story",
                "story_id": story["story_id"], "title": story["title"], "part": part,
                "found_by": story["found_by"], "stream_at": 0,
                "source": story["story_id"],
                "background": str(gameplay[(len(clips)) % len(gameplay)]),
                "narration": _part_text(story, part, of, piece, settings),
            }
            label = settings.get("hook_label", "Part {part}").format(part=part)
            clip["hook"] = f"{label}: {story['title']}"
            print(f"  {clip['id']}: part {part} of \"{story['title'][:60]}\"")
            build(clip, project)
            clip["caption"] = post.default_caption(clip, project)
            render(clip, project)
            clips.append(clip)
            project.save_clips(clips)
            made += 1
    print(f"Done. {made} story clips in {project.clips_dir}. Next: review")
