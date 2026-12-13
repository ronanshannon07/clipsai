# Clip pipeline: setup and daily use

This turns a streamer's stream into short vertical clips with captions, lets
you approve each one, then schedules them on TikTok, YouTube Shorts and
Instagram Reels through Buffer (free). You stay in charge: nothing is posted until
you press **Approve**.

```
stream  ->  find hype moments  ->  vertical clip + captions  ->  you approve  ->  Buffer posts  ->  you submit links
```

First campaign: **Jynxzi, Fortnite Chapter 8 stream (Dec 11)** on Content
Rewards. CORE Gaming's Fortnite campaign is next, using the same accounts.

---

## Part 1: things only you can do (about 30 minutes)

### 1. Create the social accounts

Use one name across all three, for example "Fortnite Clips Daily".
Platforms need a real person, phone verification and captchas, so this
can't be automated.

- [ ] **TikTok** account.
- [ ] **YouTube** channel (a Google account, then "Create a channel").
- [ ] **Instagram** account, then switch it to a **Professional > Creator**
      account (Settings > Account type). Buffer can only post to
      professional accounts.
- [ ] For the first 2-3 days, use each app normally for 10 minutes a day:
      watch and like Fortnite videos. New accounts that only post tend to
      get shown to nobody.

### 2. Join the campaign

- [ ] On Content Rewards, open the Jynxzi campaign and press **Join**.
- [ ] Read its rules. If it gives you a footage folder or required tags,
      note them; you'll paste them into the settings below.

### 3. Buffer (free)

Buffer is what actually posts the videos. Its free plan covers exactly
three accounts, holds up to 10 waiting posts per account, and lets the
pipeline post for you.

- [ ] Sign up at buffer.com (free plan, no card needed).
- [ ] Press **Connect channels** and connect TikTok, YouTube and Instagram.
- [ ] Open **publish.buffer.com/settings/api** and create an **API key**.
      Treat it like a password: don't paste it into chats or files you share.

If you'd rather not use any service at all, set `service = "manual"` in the
settings. Then `schedule` puts each approved clip and its caption in a
folder, and you upload them yourself in the TikTok, YouTube and Instagram
apps. Postiz Cloud ($29/month) is also built in for later, if you outgrow
Buffer's three accounts.

---

## Part 2: install on your computer (once, about 20 minutes)

The pipeline runs on your own PC (or a cheap rented server). These steps are
for Windows.

1. **Install Python**: open the Microsoft Store, search "Python 3.12",
   install it.
2. **Install ffmpeg** (the video tool): press the Windows key, type
   `powershell`, open it, and paste:
   ```
   winget install Gyan.FFmpeg
   ```
   Close PowerShell and open it again afterwards.
3. **Get the pipeline**: download `clip-pipeline.zip` to your Downloads
   folder, then in PowerShell run:
   ```
   Expand-Archive "$HOME\Downloads\clip-pipeline.zip" "$HOME"
   ```
4. **Install its parts**: go into the folder and install:
   ```
   cd $HOME\pipeline
   python -m pip install -r requirements.txt
   ```
5. **Save your Buffer key** so the pipeline can use it (replace the text in
   quotes with your key):
   ```
   setx BUFFER_API_KEY "paste-your-key-here"
   ```
   Close PowerShell and open it again.
6. **Settings file**: copy `config.example.toml` and name the copy
   `config.toml`. Open it with Notepad. It is already set up for the
   Jynxzi campaign: only 02:42:00 to 04:50:00 of the Dec 11 stream is
   used, and every caption gets `#ad #Fortnite #Jynxzi`. Fill in one of:
   - `footage_folder`: download the footage from **Reference materials** on
     the campaign page into a folder, and put that folder's path here
     (preferred). If that download is already cut to just the allowed
     part, set `start_at` and `end_at` to `0`.
   - `vod_url`: the link to Jynxzi's Dec 11 stream on Twitch. Only the
     allowed part is downloaded.
7. **Link your channels**: run
   ```
   python -m clip_pipeline channels
   ```
   It prints an `id` for each account. Paste them into `tiktok`, `youtube`
   and `instagram` under `[buffer]` in `config.toml`.

A computer with an NVIDIA graphics card makes captions much faster, but it
works without one.

---

## Part 3: making and posting clips

Run these in PowerShell from the pipeline folder.

### Make clips
```
python -m clip_pipeline make
```
Downloads the stream, finds the loudest reactions (screams, laughs, big
plays), cuts 20-45 second clips, makes them vertical, and adds captions and a
hook line at the top. A long stream takes a while; leave it running.

The first time, it uses the **blur** layout (whole stream in the middle). For
the **split** layout (webcam on top, gameplay below, which usually does
better), run `python -m clip_pipeline frame`, open `frame.png` in the `work`
folder, read where the webcam is off the yellow grid, put those numbers into
`facecam` in `config.toml`, set `style = "split"`, and run `make` again on a
fresh work folder.

### Review
```
python -m clip_pipeline review
```
A page opens in your browser. For each clip: watch it, fix the hook text or
caption if you want, then **Approve** or **Reject**. Only approve clips you'd
watch yourself; weak clips hurt the account. Press Ctrl+C in PowerShell when
done.

### Schedule
```
python -m clip_pipeline schedule --dry-run
python -m clip_pipeline schedule
```
The first line shows what would happen; the second does it. Each approved
clip goes to all three platforms at the next free time slot (12:30, 17:00 and
20:30 Irish time by default; change `post_times` in the settings). `#ad` and
the campaign tags are always added. Because Buffer's free plan holds 10
waiting posts per account, it schedules up to 9 at a time (3 days at 3 a
day). The rest wait on your PC and get added automatically as slots free
up, if you set up the top-up below.

### Keep Buffer topped up automatically (once)
This makes Windows run `topup.bat` every 30 minutes, which adds waiting
approved clips to Buffer whenever a post has gone out, for every campaign
settings file (`config.toml`, `config-core.toml`, `config-gm.toml`, ...). Only clips you
approved are ever added. In PowerShell, run:
```
schtasks /Create /SC MINUTE /MO 30 /TN "Clip top-up" /TR "$HOME\pipeline\topup.bat" /F
```
It runs while you're signed in to your PC and the PC is on. To check what
it did, open `topup.log` in the pipeline folder. To stop it:
`schtasks /Delete /TN "Clip top-up" /F`

### Submit links to Content Rewards (within 30 minutes!)
Content Rewards only pays if you submit each post's link within 30 minutes
of it going live. Around posting times, run:
```
python -m clip_pipeline links --watch
```
It beeps and prints each new link with the minutes left. Paste each one into
the campaign's submit form.

---

## Rules that keep you paid

- Always keep `#ad` and the campaign tags in the caption (the pipeline adds
  them if missing).
- Never buy views or use view bots: Content Rewards bans for it.
- Only use footage from the stream the campaign names.
- Each clip pays $1 per 1,000 views, with a $10-20 minimum (about 10-20K
  views) and a $500 cap per clip.

## The CORE Gaming campaign

`config-core.example.toml` is ready for it: Adapt (01:06:00 to 03:04:10),
JasonTheWeen (02:01:33 to 04:05:12) and Silky (00:25:30 to 02:23:50), with
`#fortnite` on every caption. Copy it to `config-core.toml`, put each
streamer's footage in its own folder and fill in the three
`footage_folder` lines, copy your three channel IDs into `[buffer]`, then add
`--config config-core.toml` to every command, for example:
```
python -m clip_pipeline make --config config-core.toml
```
