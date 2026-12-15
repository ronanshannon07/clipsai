"""Run with: python -m clip_pipeline <command>

  make       download the stream, find moments, render clips with captions
             (with a [story] section: narrated story clips over gameplay;
             with a [bubble] section: bubble wrap clips)
  rerender   rebuild not-yet-scheduled clips with the current caption settings
  record     wait for the [source] live_url streamer to go LIVE and record
             every LIVE into the footage folder (keep it running)
  frame      save a still with a grid, to set the facecam position
  review     open the review page to approve or reject clips
  channels   list your Buffer/Postiz channels and their IDs
  schedule   schedule approved clips (add --dry-run to preview);
             with service = "manual" it exports them for hand upload
  links      show live links to submit to Content Rewards (add --watch);
             --since 40m prints unsubmitted links as JSON lines,
             --mark-submitted <post id> records one as submitted
"""
import argparse
import json
import time
from datetime import timedelta
from pathlib import Path

from . import config, fetch, moments, post, render, review

DEFAULT_HOOKS = [
    "{streamer} was NOT ready for this",
    "Rate {streamer}'s reaction 1-10",
    "{streamer}'s chat went insane",
    "How did {streamer} pull this off?",
    "The moment {streamer} lost it",
    "{streamer} did NOT see this coming",
    "POV: you're in {streamer}'s lobby",
    "This is peak {streamer}",
]


def make(project):
    from . import bubblewrap, captions, stories

    if project.section("story"):
        return stories.make(project)
    if project.section("bubble"):
        return bubblewrap.make(project)
    clips = project.load_clips()
    known = {(c["source"], c["start"]) for c in clips}
    hooks = project.section("captions").get("hooks") or DEFAULT_HOOKS
    cap = project.section("captions")

    for footage in fetch.fetch(project):
        video = footage.video
        print(f"Finding moments in {video.name} ...")
        found = moments.find_moments(footage, project)
        print(f"  {len(found)} moments")
        for m in found:
            if (m["source"], m["start"]) in known:
                continue
            clip = {**m, "id": f"clip{len(clips) + 1:03d}", "status": "pending"}
            streamer = footage.streamer or project.section("campaign")["streamer"]
            clip["hook"] = clip.pop("hook", None) or hooks[len(clips) % len(hooks)].format(streamer=streamer)
            # [captions] spoken = false: no speech to caption (only the hook text).
            if cap.get("enabled", True) and cap.get("spoken", True):
                clip["words"] = captions.transcribe_words(
                    video, clip["start"], clip["end"], cap.get("model", "small"))
                hits = captions.blocked_words(clip["words"], cap)
                if hits:
                    # Keep the record so the same moment isn't picked again.
                    clip.update(status="rejected", reason="blocked words: " + ", ".join(sorted(set(hits))))
                    print(f"  skipping {clip['id']}: {clip['reason']}")
                    clips.append(clip)
                    project.save_clips(clips)
                    continue
            clip["caption"] = post.default_caption(clip, project)
            if clip.get("post_text"):
                tags = " ".join(post.hashtags(project) + clip.get("extra_tags", []))
                clip["caption"] = f"{clip['post_text']}\n\n{tags}"
            print(f"  rendering {clip['id']} ({clip['end'] - clip['start']:.0f}s)")
            render.render(clip, project)
            clips.append(clip)
            project.save_clips(clips)
    print(f"Done. {len(clips)} clips in {project.clips_dir}. Next: review")


def duration(text: str) -> timedelta:
    """"40m", "2h" or "90" (minutes)."""
    text = text.strip().lower()
    unit = {"m": 1, "h": 60}.get(text[-1])
    return timedelta(minutes=float(text[:-1] if unit else text) * (unit or 1))


def main():
    parser = argparse.ArgumentParser(prog="clip_pipeline", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["make", "record", "rerender", "frame", "review", "channels", "schedule", "links"])
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--since", help="for `links`: only posts live within this time, e.g. 40m or 2h")
    parser.add_argument("--mark-submitted", metavar="POST_ID", help="for `links`")
    parser.add_argument("--at", type=float, default=600, help="seconds into the stream, for `frame`")
    args = parser.parse_args()
    project = config.load(args.config)

    if args.command == "make":
        make(project)
    elif args.command == "record":
        source = project.section("source")
        if not source.get("live_url") or not source.get("footage_folder"):
            raise SystemExit("record needs live_url and footage_folder in [source].")
        folder = Path(source["footage_folder"]).expanduser()
        if not folder.is_absolute():
            folder = project.root / folder
        print(f"Watching {source['live_url']} (Ctrl+C to stop) ...")
        fetch.record_live(source["live_url"], folder)
    elif args.command == "rerender":
        clips = project.load_clips()
        for clip in clips:
            if clip.get("status") in ("pending", "approved") and clip.get("file"):
                print(f"  re-rendering {clip['id']}")
                render.render(clip, project)
                clip["version"] = clip.get("version", 0) + 1
                project.save_clips(clips)
        print("Done.")
    elif args.command == "frame":
        footage = fetch.fetch(project)[0]
        out = render.grid_frame(footage.video, footage.start + args.at, project.work / "frame.png")
        print(f"Saved {out}. Read the webcam's left edge (x), top (y), width (w) and height (h) off the grid.")
    elif args.command == "review":
        review.serve(project)
    elif args.command == "channels":
        service = post.publisher_settings(project).get("service", "buffer")
        print(f"Asking {service} for your channels ...")
        for c in post.client(project).channels():
            print(f"{c['platform']:<22} {c['name']:<30} id = {c['id']}")
    elif args.command == "schedule":
        post.schedule(project, dry_run=args.dry_run)
    elif args.command == "links" and args.mark_submitted:
        if not post.mark_submitted(project, args.mark_submitted):
            raise SystemExit(f"No clip has post {args.mark_submitted}")
        print(f"Marked {args.mark_submitted} as submitted")
    elif args.command == "links" and args.since:
        for row in post.live_links(project, since=duration(args.since), unsubmitted_only=True):
            print(json.dumps(row))
    elif args.command == "links":
        seen = set()
        while True:
            for row in post.live_links(project):
                if args.watch and row["url"] in seen:
                    continue
                seen.add(row["url"])
                note = f"{row['minutes_left']} min left" if row["minutes_left"] > 0 else "window passed"
                print(f"\a{row['platform']:<12} {row['url']}  ({note})")
            if not args.watch:
                break
            time.sleep(120)


if __name__ == "__main__":
    main()
