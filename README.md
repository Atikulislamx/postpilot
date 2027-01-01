# PostPilot by Atikul Islam Rabbi

**Open source (MIT) · Free for everyone · [atikulislam.me](https://atikulislam.me)**

Point PostPilot at a folder of videos. It does everything else: builds the
queue, writes captions and hashtags, and schedules your posts to
**Facebook and YouTube** automatically.

**The 50 rule:** PostPilot schedules at most **50 videos at a time** —
post 1 a day or 2 a day, your choice. When those are posted, build the
next batch of 50. Simple, safe, and always inside platform limits.

## How it works

1. **Settings tab (once):** paste your Facebook Page ID + Page access
   token, and/or YouTube OAuth details. Tokens stay in `config.json` on
   your own computer — never uploaded anywhere.
2. **Queue tab:** Browse to your video folder, tick Facebook / YouTube,
   set daily times (e.g. `13:00, 21:00`), pick Bangla or English captions.
3. **Build queue** — PostPilot takes the first 50 videos, writes a
   caption + hashtags for each, and assigns your daily slots.
4. **Start scheduler** — uploads happen ahead of time; Facebook and
   YouTube publish each video at its scheduled moment, even if your
   PC is off afterwards.

Features: rotating Bangla/English caption templates + hashtag sets (no two
posts identical), custom caption template with `{title}`, duplicate files
skipped, 3 retries with backoff, queue survives restarts, dry-run mode to
preview everything before uploading, official APIs only (no browser bots,
no password sharing).

## Platform setup

### Facebook Page
1. developers.facebook.com → create an app → add **Pages API**.
2. Graph API Explorer → Page access token with `pages_manage_posts`,
   `pages_read_engagement`, `pages_show_list` (exchange for long-lived,
   then take the Page token from `GET /me/accounts`).
3. Paste **Page ID** + **Page token** in Settings. Videos upload
   unpublished with `scheduled_publish_time`.

### YouTube
1. Google Cloud Console → enable **YouTube Data API v3** → OAuth client
   (Desktop) for Client ID/Secret.
2. Authorize once with scope `youtube.upload` to get a refresh token
   (OAuth Playground works). Paste all three in Settings.
   Uploads are private with `publishAt`; YouTube publishes on schedule.

## AI Engine (v2.0)

Settings → AI Engine: choose **Gemini / OpenAI / Groq / OpenRouter /
Ollama (local) / None** and paste your own API key. With AI on, PostPilot
looks at video frames and writes the Bangla/English caption, hashtags and
first comment per video, picks the best thumbnail frame, and warns about
watermark/policy risks. If one provider's quota ends, it automatically
falls back to the next. With **None**, captions are still unique for every
video (built from filename + rotating templates, never repeated).

Also in v2.0: **Clear queue** button (wrong folder? start fresh),
**Edit selected** (change any video's date, time, caption, first comment),
**AI best times** (analyses your Page's recent posts and sets the hours
that get the most engagement), and scheduled videos move to a
`Scheduled_PostPilot` folder so they never queue twice.

## Honest limits

- Post only content you own or have rights to. Reposting others' videos
  can trigger "unoriginal content" policies and hurt monetization/reach.
- Facebook accepts schedules roughly 10 minutes to 30 days ahead;
  50 videos at 2/day = 25 days, inside the window. At 1/day, build
  batches of 30 or refill sooner.
- YouTube API allows about 100 uploads/day per project.
- Instagram and TikTok support is planned (Phase 2/3).

## Run from source

```
pip install -r requirements.txt
python postpilot.py
```

Or download `PostPilot.exe` from Releases — no install needed.

## License

MIT — use it, fork it, build on it. Credit appreciated:
**PostPilot by Atikul Islam Rabbi — https://atikulislam.me**
