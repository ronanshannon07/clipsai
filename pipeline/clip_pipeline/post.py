"""Schedule approved clips on TikTok, YouTube Shorts and Instagram through Postiz,
and list the live links to submit to Content Rewards."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

PLATFORMS = ("tiktok", "youtube", "instagram")


class Postiz:
    def __init__(self, settings: dict):
        key = os.environ.get("POSTIZ_API_KEY", "").strip()
        if not key:
            raise SystemExit(
                "POSTIZ_API_KEY is not set. Copy your key from Postiz > Settings > "
                "Public API (see SETUP.md)."
            )
        self.url = settings.get("url", "https://api.postiz.com/public/v1").rstrip("/")
        self.session = requests.Session()
        self.session.headers["Authorization"] = key

    def _check(self, response):
        if response.status_code >= 400:
            raise SystemExit(f"Postiz said {response.status_code}: {response.text[:500]}")
        return response.json()

    def integrations(self) -> list[dict]:
        return self._check(self.session.get(f"{self.url}/integrations", timeout=30))

    def upload(self, path: Path) -> dict:
        with open(path, "rb") as f:
            return self._check(self.session.post(
                f"{self.url}/upload", files={"file": (path.name, f, "video/mp4")}, timeout=600
            ))

    def create(self, body: dict) -> list[dict]:
        return self._check(self.session.post(f"{self.url}/posts", json=body, timeout=60))

    def posts(self, start: datetime, end: datetime) -> list[dict]:
        params = {"startDate": start.isoformat(), "endDate": end.isoformat()}
        return self._check(self.session.get(f"{self.url}/posts", params=params, timeout=30))["posts"]


def hashtags(project) -> list[str]:
    campaign = project.section("campaign")
    tags = ["#ad", *campaign.get("required_tags", []), *campaign.get("niche_tags", [])]
    seen, out = set(), []
    for tag in tags:
        tag = tag if tag.startswith("#") else f"#{tag}"
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def default_caption(clip: dict, project) -> str:
    return f"{clip.get('hook', '').strip()}\n\n{' '.join(hashtags(project))}".strip()


def with_required_tags(caption: str, project) -> str:
    """Campaigns reject posts without #ad and their own tags, so never drop them."""
    required = ["#ad", *project.section("campaign").get("required_tags", [])]
    missing = [t for t in required if t.lower() not in caption.lower().split()]
    return f"{caption} {' '.join(missing)}".strip() if missing else caption


def platform_settings(platform: str, identifier: str, clip: dict, project) -> dict:
    title = (clip.get("hook") or project.section("campaign")["streamer"]).strip()
    if platform == "tiktok":
        return {
            "__type": identifier,
            "title": title[:90],
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "duet": False,
            "stitch": False,
            "comment": True,
            "autoAddMusic": "no",
            # Paid campaign clips are branded content under TikTok's rules.
            "brand_content_toggle": True,
            "brand_organic_toggle": False,
            "video_made_with_ai": False,
            "content_posting_method": "DIRECT_POST",
        }
    if platform == "youtube":
        tags = [t.lstrip("#") for t in hashtags(project) if t != "#ad"]
        return {
            "__type": identifier,
            "title": f"{title} #Shorts"[:100],
            "type": "public",
            "selfDeclaredMadeForKids": "no",
            "tags": [{"value": t, "label": t} for t in tags],
        }
    return {"__type": identifier, "post_type": "post", "collaborators": []}


def next_slots(project, taken: set[str], count: int) -> list[datetime]:
    settings = project.section("postiz")
    zone = ZoneInfo(settings.get("timezone", "Europe/Dublin"))
    times = sorted(settings.get("post_times", ["12:30", "17:00", "20:30"]))
    now = datetime.now(zone) + timedelta(minutes=15)
    slots, day = [], now.date()
    while len(slots) < count:
        for t in times:
            hour, minute = map(int, t.split(":"))
            slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            if slot > now and slot.isoformat() not in taken:
                slots.append(slot)
                if len(slots) == count:
                    break
        day += timedelta(days=1)
    return slots


def schedule(project, dry_run: bool = False) -> list[dict]:
    settings = project.section("postiz")
    channels = {p: settings.get(p, "").strip() for p in PLATFORMS if settings.get(p, "").strip()}
    if not channels:
        raise SystemExit("Add your Postiz channel IDs to [postiz] (run the `channels` command).")

    clips = project.load_clips()
    ready = [c for c in clips if c.get("status") == "approved"]
    if not ready:
        print("No approved clips. Run the `review` command first.")
        return []

    client = None if dry_run else Postiz(settings)
    identifiers = {p: p for p in channels}
    if client:
        known = {i["id"]: i["identifier"] for i in client.integrations()}
        for platform, channel in channels.items():
            if channel not in known:
                raise SystemExit(f"Postiz has no channel {channel} ({platform}).")
            identifiers[platform] = known[channel]

    taken = {c["scheduled_for"] for c in clips if c.get("scheduled_for")}
    done = []
    for clip, slot in zip(ready, next_slots(project, taken, len(ready))):
        media = client.upload(Path(clip["file"])) if client else {"id": "dry-run", "path": clip["file"]}
        caption = with_required_tags(clip.get("caption") or default_caption(clip, project), project)
        body = {
            "type": "schedule",
            "date": slot.astimezone(timezone.utc).isoformat(),
            "shortLink": False,
            "tags": [],
            "posts": [
                {
                    "integration": {"id": channel},
                    "value": [{"content": caption, "image": [{"id": media["id"], "path": media["path"]}]}],
                    "settings": platform_settings(platform, identifiers[platform], clip, project),
                }
                for platform, channel in channels.items()
            ],
        }
        if dry_run:
            print(f"Would schedule {clip['id']} for {slot:%a %d %b %H:%M} on {', '.join(channels)}")
            continue
        created = client.create(body)
        clip["status"] = "scheduled"
        clip["scheduled_for"] = slot.isoformat()
        clip["postiz_posts"] = [p["postId"] for p in created]
        project.save_clips(clips)
        done.append(clip)
        print(f"Scheduled {clip['id']} for {slot:%a %d %b %H:%M}")
    return done


def live_links(project) -> list[dict]:
    """Posts that went live recently, with minutes left to submit them."""
    settings = project.section("postiz")
    window = int(settings.get("submit_within_minutes", 30))
    ours = {pid for c in project.load_clips() for pid in c.get("postiz_posts", [])}
    now = datetime.now(timezone.utc)
    rows = []
    for post in Postiz(settings).posts(now - timedelta(hours=6), now + timedelta(hours=1)):
        if post["id"] not in ours or not post.get("releaseURL"):
            continue
        published = datetime.fromisoformat(post["publishDate"].replace("Z", "+00:00"))
        left = window - (now - published).total_seconds() / 60
        rows.append({
            "platform": post["integration"]["providerIdentifier"],
            "url": post["releaseURL"],
            "minutes_left": round(left),
        })
    return sorted(rows, key=lambda r: r["minutes_left"], reverse=True)
