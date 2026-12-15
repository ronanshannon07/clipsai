"""Word-by-word captions, burned into the clip as an .ass subtitle file."""
import subprocess
from functools import lru_cache
from pathlib import Path

WIDTH, HEIGHT = 1080, 1920

HEADER = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Arial Black,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Hook,Arial Black,72,&H00000000,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,140,1
Style: HookOutline,Arial Black,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,8,0,8,80,80,140,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

HIGHLIGHT = r"{\c&H00FFFF&}"  # yellow, ASS colours are BGR
PLAIN = r"{\c&HFFFFFF&}"


# "word*" matches anything starting with it; plain entries match the whole word.
# Slurs always get a clip thrown out: platforms remove these and campaigns reject them.
SLURS = ["nigg*", "faggot*", "fag", "fags", "retard*", "tranny", "trannies",
         "chink", "chinks", "spic", "spics", "kike", "kikes"]
# Swearing is handled by [captions] profanity: "mask" (f***), "drop" or "keep".
PROFANITY = ["fuck*", "shit*", "cunt*", "bitch*", "whore*", "slut*"]


def _plain(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalpha())


def _matches(text: str, patterns: list[str]) -> bool:
    word = _plain(text)
    return bool(word) and any(
        word.startswith(p[:-1]) if p.endswith("*") else word == p for p in patterns)


def _profanity_mode(settings: dict) -> str:
    return settings.get("profanity", "mask")


def blocked_words(words: list[dict], settings: dict) -> list[str]:
    """Spoken words that mean the clip should be skipped."""
    patterns = SLURS + [p.lower() for p in settings.get("extra_blocked_words", [])]
    if _profanity_mode(settings) == "drop":
        patterns += PROFANITY
    return [_plain(w["text"]) for w in words if _matches(w["text"], patterns)]


def mask(text: str, settings: dict) -> str:
    """"fucking" -> "f******" when profanity = "mask"."""
    if _profanity_mode(settings) != "mask" or not _matches(text, PROFANITY):
        return text
    first = next((i for i, ch in enumerate(text) if ch.isalpha()), 0)
    return "".join(ch if i <= first or not ch.isalpha() else "*" for i, ch in enumerate(text))


@lru_cache(maxsize=1)
def _model(size: str):
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="auto", compute_type="default")


def transcribe_words(video: Path, start: float, end: float, size: str) -> list[dict]:
    """Words spoken in [start, end], with times relative to the clip start."""
    import numpy as np

    # Decode with ffmpeg straight to 16 kHz mono float samples. faster-whisper's
    # own decoder (PyAV) breaks with newer PyAV releases, so it is not used.
    pcm = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-ss", str(start), "-to", str(end),
         "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout
    audio = np.frombuffer(pcm, np.float32).copy()
    if audio.size == 0:
        return []
    segments, _ = _model(size).transcribe(audio, word_timestamps=True, vad_filter=True)
    words = []
    for segment in segments:
        for w in segment.words or []:
            text = w.word.strip()
            if text:
                words.append({"text": text, "start": round(w.start, 2), "end": round(w.end, 2)})
    return words


def _time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def visible_words(words: list[dict], settings: dict) -> list[dict]:
    """Words shown in the captions, without [captions] hide_words (e.g. a brand
    the campaign doesn't want spelled out). "smart" goes too when it comes
    right before a hidden "glass..." word ("smart glasses")."""
    hidden = [h.lower() for h in settings.get("hide_words", [])]
    if not hidden:
        return words
    drop = [_matches(w["text"], hidden) for w in words]
    for i in range(len(words) - 1):
        if drop[i + 1] and _plain(words[i]["text"]) == "smart" \
                and _plain(words[i + 1]["text"]).startswith("glass"):
            drop[i] = True
    return [w for w, d in zip(words, drop) if not d]


def header(settings: dict) -> str:
    """Styles, with [captions] hook_font / hook_size / hook_top (pixels from
    the top) / hook_outline / hook_bold when a campaign wants its hook text in
    a set font and place."""
    text = HEADER
    font = settings.get("hook_font")
    size = settings.get("hook_size")
    top = settings.get("hook_top")
    for name in ("Hook", "HookOutline"):
        line = next(l for l in text.splitlines() if l.startswith(f"Style: {name},"))
        parts = line.split(",")
        if font:
            parts[1] = font
        if size:
            parts[2] = str(int(size))
        if top is not None:
            parts[21] = str(int(top))
        if settings.get("hook_outline") is not None:
            parts[16] = str(settings["hook_outline"])
        if settings.get("hook_bold") is not None:
            parts[7] = "-1" if settings["hook_bold"] else "0"
        text = text.replace(line, ",".join(parts))
    return text


def build_ass(words: list[dict], hook: str, caption_y: int, settings: dict, duration: float) -> str:
    lines = [header(settings)]
    hook = _escape(hook.strip())
    if settings.get("hook_case", "upper") == "upper":
        hook = hook.upper()
    if hook:
        hook_end = min(float(settings.get("hook_seconds", 3.5)), duration)
        style = "HookOutline" if settings.get("hook_style") == "outline" else "Hook"
        # {\q0}: wrap long hooks into even lines instead of running off screen.
        lines.append(f"Dialogue: 1,{_time(0)},{_time(hook_end)},{style},,0,0,0,,{{\\q0}}{hook}")

    words = visible_words(words, settings)
    per_line = max(1, int(settings.get("words_per_line", 3)))
    for i in range(0, len(words), per_line):
        group = words[i:i + per_line]
        group_end = words[i + per_line]["start"] if i + per_line < len(words) else group[-1]["end"] + 0.3
        for j, word in enumerate(group):
            if word["start"] >= duration:
                continue
            show_until = group[j + 1]["start"] if j + 1 < len(group) else group_end
            text = " ".join(
                (HIGHLIGHT if k == j else PLAIN) + _escape(mask(w["text"], settings)).upper()
                for k, w in enumerate(group)
            )
            lines.append(
                f"Dialogue: 0,{_time(word['start'])},{_time(min(show_until, duration))},"
                f"Caption,,0,0,0,,{{\\pos({WIDTH // 2},{caption_y})}}{text}"
            )
    return "\n".join(lines) + "\n"
