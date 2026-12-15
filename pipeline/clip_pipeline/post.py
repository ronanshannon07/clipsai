"""Schedule approved clips on TikTok, YouTube Shorts and Instagram, and list
the live links to submit to Content Rewards.

Three ways to publish, set by [publisher] service in the settings:
  buffer  - Buffer's free plan (3 channels, 10 queued posts each, API included)
  postiz  - Postiz Cloud (paid, more channels)
  manual  - no account: export videos + captions to upload yourself
"""
import base64
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

PLATFORMS = ("tiktok", "youtube", "instagram")
YOUTUBE_GAMING_CATEGORY = "20"


def _api_key(name: str, where: str) -> str:
    key = os.environ.get(name, "").strip()
    if not key:
        raise SystemExit(f"{name} is not set. Copy your key from {where} (see SETUP.md).")
    return key


RECONNECTED = (
    "Buffer doesn't know one of your channel IDs any more. This happens when an "
    "account is reconnected in Buffer (it gets a new ID). Run `python -m clip_pipeline "
    "channels` and copy the new IDs into your settings file."
)


def _check_channel_access(message: str) -> None:
    if "can not access the specified channel" in message.lower():
        raise SystemExit(f"{RECONNECTED}\n(Buffer said: {message})")


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class Buffer:
    API = "https://api.buffer.com"
    UPLOADS = "https://uploads.buffer.com/uploads"

    def __init__(self, settings: dict):
        self.session = requests.Session()
        # Each Buffer account has its own key, so a campaign can name its own setting.
        key_name = settings.get("api_key_setting", "BUFFER_API_KEY")
        self.session.headers["Authorization"] = "Bearer " + _api_key(
            key_name, "publish.buffer.com/settings/api")
        self._org = settings.get("organization_id", "").strip()

    def _gql(self, query: str, variables: dict | None = None) -> dict:
        response = self.session.post(self.API, json={"query": query, "variables": variables or {}}, timeout=60)
        if response.status_code >= 400:
            raise SystemExit(f"Buffer said {response.status_code}: {response.text[:500]}")
        data = response.json()
        if data.get("errors"):
            for e in data["errors"]:
                _check_channel_access(e.get("message", ""))
            raise SystemExit("Buffer said: " + "; ".join(e.get("message", "") for e in data["errors"]))
        return data["data"]

    def organizations(self) -> list[dict]:
        return self._gql("query { account { organizations { id name } } }")["account"]["organizations"]

    def _channels_in(self, org: str) -> list[dict]:
        found = self._gql(
            "query($org: OrganizationId!) { channels(input: { organizationId: $org }) { id service name } }",
            {"org": org},
        )["channels"]
        return [{"id": c["id"], "platform": c["service"], "name": c.get("name") or "", "org": org}
                for c in found]

    @property
    def org(self) -> str:
        """The organization holding your channels (Buffer accounts can have several)."""
        if not self._org:
            orgs = self.organizations()
            if not orgs:
                raise SystemExit("Your Buffer account has no organization.")
            self._org = next((o["id"] for o in orgs if self._channels_in(o["id"])), orgs[0]["id"])
        return self._org

    def channels(self) -> list[dict]:
        found = []
        for o in self.organizations():
            found += self._channels_in(o["id"])
        if not found:
            names = ", ".join(o["name"] for o in self.organizations()) or "none"
            print(f"Buffer answered, but found no channels (organizations: {names}). "
                  "Check the accounts show as connected at publish.buffer.com, "
                  "and that the API key was made while signed in to that Buffer account.")
        return found

    def upload(self, path: Path) -> str:
        meta = ",".join(
            f"{k} {base64.b64encode(v.encode()).decode()}"
            for k, v in {"filename": path.name, "organizationId": self.org}.items()
        )
        data = path.read_bytes()
        response = self.session.post(self.UPLOADS, data=data, timeout=900, headers={
            "Tus-Resumable": "1.0.0",
            "Upload-Length": str(len(data)),
            "Upload-Metadata": meta,
            "Content-Type": "application/offset+octet-stream",
        })
        if response.status_code >= 400:
            raise SystemExit(f"Buffer upload failed {response.status_code}: {response.text[:300]}")
        try:
            asset = response.json()
        except ValueError:
            asset = {}
        if not asset.get("id"):
            # Server took the upload slot but not the bytes: send them now.
            location = requests.compat.urljoin(self.UPLOADS, response.headers["Location"])
            response = self.session.patch(location, data=data, timeout=900, headers={
                "Tus-Resumable": "1.0.0", "Upload-Offset": "0",
                "Content-Type": "application/offset+octet-stream",
            })
            asset = response.json()
        return asset["id"]

    def publish(self, clip: dict, caption: str, slot: datetime, channels: dict, project) -> list[str]:
        asset = self.upload(Path(clip["file"]))
        title = (clip.get("hook") or project.section("campaign")["streamer"]).strip()
        metadata = {
            "tiktok": {"isBrandedContent": paid(project)},  # paid campaign = TikTok "Paid partnership"
            "youtube": {"title": title[:100], "categoryId": youtube_category(project),
                        "type": "short", "privacy": "public", "madeForKids": False},
            "instagram": {"type": "reel", "shouldShareToFeed": True},
        }
        posted_to = clip.setdefault("posted_to", {})
        for platform, channel in channels.items():
            if platform in posted_to:
                continue  # already scheduled on an earlier (interrupted) run
            result = self._gql(
                """mutation($input: CreatePostInput!) { createPost(input: $input) {
                     ... on PostActionSuccess { post { id } }
                     ... on MutationError { message } } }""",
                {"input": {
                    "text": caption,
                    "channelId": channel,
                    "schedulingType": "automatic",
                    "mode": "customScheduled",
                    "dueAt": slot.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "assets": [{"video": {"id": asset}}],
                    "metadata": {platform: metadata[platform]},
                }},
            )["createPost"]
            if "message" in result:
                _check_channel_access(result["message"])
                # e.g. Buffer's 2-a-day YouTube cap: keep the other platforms going.
                clip.setdefault("skipped", {})[platform] = result["message"]
                print(f"  {platform}: Buffer refused it ({result['message']})")
                continue
            posted_to[platform] = result["post"]["id"]
        if not posted_to:
            raise SystemExit(f"Buffer refused {clip['id']} on every platform: {clip.get('skipped')}")
        return list(posted_to.values())

    def live(self, post_ids: set[str], channels: dict) -> list[dict]:
        by_channel = {v: k for k, v in channels.items()}
        # Values written inline (JSON strings are valid GraphQL strings), so the
        # query doesn't depend on the names of Buffer's ID types.
        edges = self._gql(
            "query { posts(first: 100, input: { organizationId: %s, filter: { status: [sent], "
            "channelIds: [%s] } }) { edges { node { id status dueAt channelId externalLink } } } }"
            % (json.dumps(self.org), ", ".join(json.dumps(c) for c in channels.values()))
        )["posts"]["edges"]
        return [
            {"post_id": n["id"], "platform": by_channel.get(n["channelId"], "?"),
             "status": n.get("status", "sent"), "url": n["externalLink"],
             "published": _parse_time(n["dueAt"])}
            for n in (e["node"] for e in edges)
            if n["id"] in post_ids and n.get("externalLink")
        ]


class Postiz:
    def __init__(self, settings: dict):
        self.url = settings.get("url", "https://api.postiz.com/public/v1").rstrip("/")
        self.session = requests.Session()
        self.session.headers["Authorization"] = _api_key(
            "POSTIZ_API_KEY", "Postiz > Settings > Public API")
        self._identifiers = None

    def _check(self, response):
        if response.status_code >= 400:
            raise SystemExit(f"Postiz said {response.status_code}: {response.text[:500]}")
        return response.json()

    def channels(self) -> list[dict]:
        found = self._check(self.session.get(f"{self.url}/integrations", timeout=30))
        return [{"id": i["id"], "platform": i["identifier"], "name": i["name"]} for i in found]

    def _settings(self, platform: str, identifier: str, clip: dict, project) -> dict:
        title = (clip.get("hook") or project.section("campaign")["streamer"]).strip()
        if platform == "tiktok":
            return {
                "__type": identifier, "title": title[:90], "privacy_level": "PUBLIC_TO_EVERYONE",
                "duet": False, "stitch": False, "comment": True, "autoAddMusic": "no",
                # Paid campaign clips are branded content under TikTok's rules.
                "brand_content_toggle": paid(project), "brand_organic_toggle": False,
                "video_made_with_ai": False, "content_posting_method": "DIRECT_POST",
            }
        if platform == "youtube":
            tags = [t.lstrip("#") for t in hashtags(project) if t != "#ad"]
            return {
                "__type": identifier, "title": f"{title} #Shorts"[:100], "type": "public",
                "selfDeclaredMadeForKids": "no", "tags": [{"value": t, "label": t} for t in tags],
            }
        return {"__type": identifier, "post_type": "post", "collaborators": []}

    def publish(self, clip: dict, caption: str, slot: datetime, channels: dict, project) -> list[str]:
        if self._identifiers is None:
            self._identifiers = {c["id"]: c["platform"] for c in self.channels()}
        with open(clip["file"], "rb") as f:
            media = self._check(self.session.post(
                f"{self.url}/upload", files={"file": (Path(clip["file"]).name, f, "video/mp4")}, timeout=900))
        body = {
            "type": "schedule",
            "date": slot.astimezone(timezone.utc).isoformat(),
            "shortLink": False,
            "tags": [],
            "posts": [
                {
                    "integration": {"id": channel},
                    "value": [{"content": caption, "image": [{"id": media["id"], "path": media["path"]}]}],
                    "settings": self._settings(platform, self._identifiers[channel], clip, project),
                }
                for platform, channel in channels.items()
            ],
        }
        created = self._check(self.session.post(f"{self.url}/posts", json=body, timeout=60))
        by_channel = {v: k for k, v in channels.items()}
        clip["posted_to"] = {by_channel.get(p["integration"], p["integration"]): p["postId"] for p in created}
        return list(clip["posted_to"].values())

    def live(self, post_ids: set[str], channels: dict) -> list[dict]:
        now = datetime.now(timezone.utc)
        params = {"startDate": (now - timedelta(hours=6)).isoformat(),
                  "endDate": (now + timedelta(hours=1)).isoformat()}
        posts = self._check(self.session.get(f"{self.url}/posts", params=params, timeout=30))["posts"]
        return [
            {"post_id": p["id"], "platform": p["integration"]["providerIdentifier"],
             "status": p.get("state", "PUBLISHED").lower(), "url": p["releaseURL"],
             "published": _parse_time(p["publishDate"])}
            for p in posts if p["id"] in post_ids and p.get("releaseURL")
        ]


SERVICES = {"buffer": Buffer, "postiz": Postiz}


def publisher_settings(project) -> dict:
    return project.section("publisher")


def client(project):
    service = publisher_settings(project).get("service", "buffer")
    if service not in SERVICES:
        raise SystemExit(f'[publisher] service must be "buffer", "postiz" or "manual", not "{service}".')
    return SERVICES[service](project.section(service))


def channel_ids(project) -> dict:
    service = publisher_settings(project).get("service", "buffer")
    section = project.section(service)
    return {p: section.get(p, "").strip() for p in PLATFORMS if section.get(p, "").strip()}


def ad_tag(project) -> list[str]:
    """#ad, unless the clips aren't for a campaign or the campaign says it
    isn't needed ([campaign] no_ad_tag = true)."""
    campaign = project.section("campaign")
    return [] if not paid(project) or campaign.get("no_ad_tag") else ["#ad"]


def paid(project) -> bool:
    """[campaign] paid = false is for the account's own posts (no campaign):
    no #ad, no TikTok "Paid partnership", no links to submit."""
    return bool(project.section("campaign").get("paid", True))


def youtube_category(project) -> str:
    return str(publisher_settings(project).get("youtube_category", YOUTUBE_GAMING_CATEGORY))


def hashtags(project) -> list[str]:
    campaign = project.section("campaign")
    tags = ad_tag(project) + [*campaign.get("required_tags", []), *campaign.get("niche_tags", [])]
    seen, out = set(), []
    for tag in tags:
        # "@name" is a mention (some campaigns require one), not a hashtag.
        tag = tag if tag.startswith(("#", "@")) else f"#{tag}"
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def default_caption(clip: dict, project) -> str:
    # [campaign] cta: a short question that invites comments, e.g. "Rate it 1-10".
    cta = project.section("campaign").get("cta", "").strip()
    # [campaign] credit: e.g. who made the gameplay footage, when they ask for it.
    credit = project.section("campaign").get("credit", "").strip()
    text = "\n\n".join(part for part in (clip.get("hook", "").strip(), cta, credit) if part)
    return f"{text}\n\n{' '.join(hashtags(project))}".strip()


def with_required_tags(caption: str, project) -> str:
    """Campaigns reject posts without #ad and their own tags, so never drop them."""
    required = ad_tag(project) + project.section("campaign").get("required_tags", [])
    missing = [t for t in required if t.lower() not in caption.lower().split()]
    return f"{caption} {' '.join(missing)}".strip() if missing else caption


def next_slots(project, taken: set[str], count: int) -> list[datetime]:
    settings = publisher_settings(project)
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
    if publisher_settings(project).get("service", "buffer") == "manual":
        return export(project)
    channels = channel_ids(project)
    if not channels:
        raise SystemExit("Add your channel IDs to the settings (run the `channels` command).")

    clips = project.load_clips()
    upgrade_old_clips(project, clips)
    ready = [c for c in clips if c.get("status") == "approved"]
    if not ready:
        print("No approved clips waiting.")
        return []

    # Buffer's free plan queues at most 10 posts per channel.
    limit = int(publisher_settings(project).get("max_queued", 9))
    now = datetime.now(timezone.utc).isoformat()
    queued = sum(1 for c in clips if c.get("status") == "scheduled"
                 and _parse_time(c["scheduled_for"]).astimezone(timezone.utc).isoformat() > now)
    if queued + len(ready) > limit:
        waiting = len(ready) - max(0, limit - queued)
        ready = ready[:max(0, limit - queued)]
        print(f"Scheduling {len(ready)} now; {waiting} approved clips wait until slots free up "
              f"(Buffer holds at most {limit}). topup.bat adds them automatically.")

    publisher = None if dry_run else client(project)
    taken = {c.get("scheduled_for") or c.get("pending_slot") for c in clips} - {None}
    # An interrupted run left these half-scheduled: finish them in their own slot.
    resume = [c for c in ready if c.get("pending_slot")]
    fresh = [c for c in ready if not c.get("pending_slot")]
    slots = [datetime.fromisoformat(c["pending_slot"]) for c in resume] + next_slots(
        project, taken, len(fresh))
    done = []
    try:
        for clip, slot in zip(resume + fresh, slots):
            caption = with_required_tags(clip.get("caption") or default_caption(clip, project), project)
            targets = within_daily_caps(project, clips, clip, slot, channels)
            if dry_run:
                print(f"Would schedule {clip['id']} for {slot:%a %d %b %H:%M} on {', '.join(targets)}")
                continue
            clip["pending_slot"] = slot.isoformat()
            clip["posts"] = publisher.publish(clip, caption, slot, targets, project)
            clip["status"] = "scheduled"
            clip["scheduled_for"] = clip.pop("pending_slot")
            done.append(clip)
            print(f"Scheduled {clip['id']} for {slot:%a %d %b %H:%M} on {', '.join(clip['posted_to'])}")
    finally:
        if not dry_run:
            project.save_clips(clips)
    return done


def within_daily_caps(project, clips: list, clip: dict, slot: datetime, channels: dict) -> dict:
    """Leave out platforms that already have their maximum in the 24 hours
    before the slot.

    Buffer allows at most 2 YouTube posts in any 24 hours (a rolling window,
    not a calendar day), so YouTube skips a slot when two of its posts are less
    than a day (plus a margin) before it. TikTok/Instagram get every slot."""
    caps = publisher_settings(project).get("daily_caps", {"youtube": 2})
    window = timedelta(hours=24, minutes=15)
    targets = {}
    for platform, channel in channels.items():
        cap = caps.get(platform)
        if platform in clip.get("posted_to", {}) or cap is None:
            targets[platform] = channel
            continue
        used = sum(
            1 for c in clips
            if c is not clip and platform in c.get("posted_to", {})
            and (c.get("scheduled_for") or c.get("pending_slot"))
            and abs(datetime.fromisoformat(c.get("scheduled_for") or c["pending_slot"]) - slot) < window
        )
        if used < int(cap):
            targets[platform] = channel
    return targets


def export(project) -> list[dict]:
    """Free route with no account: a folder per clip, ready to upload by hand."""
    out = project.work / "upload"
    clips = project.load_clips()
    done = []
    for clip in clips:
        if clip.get("status") != "approved":
            continue
        folder = out / clip["id"]
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(clip["file"], folder / f"{clip['id']}.mp4")
        caption = with_required_tags(clip.get("caption") or default_caption(clip, project), project)
        title = (clip.get("hook") or project.section("campaign")["streamer"]).strip()
        (folder / "caption.txt").write_text(
            f"CAPTION (TikTok, Instagram, YouTube description):\n{caption}\n\n"
            f"YOUTUBE TITLE:\n{title[:90]} #Shorts\n\n"
            + ("TikTok: turn on 'Content disclosure > Paid partnership'.\n"
               "Submit each link to Content Rewards within 30 minutes of posting.\n"
               if paid(project) else ""),
            encoding="utf-8",
        )
        clip["status"] = "exported"
        done.append(clip)
    project.save_clips(clips)
    print(f"{len(done)} clips ready to upload in {out}")
    return done


def campaign_key(project) -> str:
    """Short campaign name, e.g. "jynxzi" or "core"."""
    return project.section("campaign").get("key") or project.slug.split("-")[0]


def upgrade_old_clips(project, clips: list) -> None:
    """Clips scheduled before `posted_to` existed only list post IDs, in the
    order the platforms were posted (tiktok, youtube, instagram, as configured)."""
    platforms = list(channel_ids(project))
    for clip in clips:
        if clip.get("posts") and not clip.get("posted_to"):
            clip["posted_to"] = dict(zip(platforms, clip["posts"]))


def _post_ids(clip: dict) -> list[str]:
    return list(clip.get("posted_to", {}).values()) or clip.get("posts", [])


def live_links(project, since: timedelta | None = None, unsubmitted_only: bool = False) -> list[dict]:
    """Posts that went live recently, with minutes left to submit them."""
    window = int(publisher_settings(project).get("submit_within_minutes", 30))
    if not paid(project):
        return []  # not a campaign: nothing to submit
    clips = project.load_clips()
    clip_of = {pid: c for c in clips for pid in _post_ids(c)}
    if not clip_of:
        return []
    now = datetime.now(timezone.utc)
    rows = []
    for row in client(project).live(set(clip_of), channel_ids(project)):
        clip = clip_of[row["post_id"]]
        published = row.pop("published")
        if since and now - published > since:
            continue
        if unsubmitted_only and row["post_id"] in clip.get("submitted", []):
            continue
        row["clip"] = clip["id"]
        row["campaign"] = campaign_key(project)
        row["minutes_left"] = round(window - (now - published).total_seconds() / 60)
        rows.append(row)
    return sorted(rows, key=lambda r: r["minutes_left"], reverse=True)


def mark_submitted(project, post_id: str) -> bool:
    """Remember a link was submitted to Content Rewards, so it is never sent twice."""
    clips = project.load_clips()
    for clip in clips:
        if post_id in _post_ids(clip):
            if post_id not in clip.setdefault("submitted", []):
                clip["submitted"].append(post_id)
                project.save_clips(clips)
            return True
    return False
