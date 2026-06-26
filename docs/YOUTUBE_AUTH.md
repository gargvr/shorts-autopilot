# YouTube API & OAuth

Two separate Google credentials do two separate jobs:

| Credential | Reads/writes | Where it's used |
|------------|--------------|-----------------|
| **API key** | Public search (read-only) | `discover.py` — finding source videos |
| **OAuth client** | Uploads to *your* channel | `upload_run.py` — posting |

You can run discovery and make clips with only the API key. The OAuth client is needed solely for auto-upload.

## API key (discovery)

1. [console.cloud.google.com](https://console.cloud.google.com) → create/select a project.
2. **APIs & Services → Enable APIs and Services** → search **YouTube Data API v3** → Enable.
3. **APIs & Services → Credentials → Create credentials → API key**.
4. Paste into `.env` as `YOUTUBE_API_KEY=...`.

The Data API has a daily quota (10,000 units by default). Each discovery search costs ~100 units, so an hourly autopilot uses a small fraction of it.

## OAuth client (uploading)

1. Same project → **APIs & Services → OAuth consent screen**. Choose **External**, give it a name, add your email. Add yourself under **Test users** (so you can authorise without Google verifying the app).
2. **Credentials → Create credentials → OAuth client ID → Application type: Desktop app**.
3. Copy the client ID and secret into `.env`:
   ```
   YOUTUBE_CLIENT_ID=xxxx.apps.googleusercontent.com
   YOUTUBE_CLIENT_SECRET=xxxx
   ```

### First upload = one-time consent

The first time you run with uploading enabled, a browser window opens. Pick the Google account that owns the channel, approve the scopes (`youtube.upload`, `youtube.readonly`), and you're done. A refresh token is saved to `clips_auto/.yt_token.json` (gitignored) and reused silently after that.

Scopes requested:
- `https://www.googleapis.com/auth/youtube.upload` — post videos
- `https://www.googleapis.com/auth/youtube.readonly` — read your channel

### Reusing an existing token

Already have a `youtube_token.json` from another tool? Point at it:

```bash
python clips_auto/upload_run.py --run <name> --go --token-file path/to/youtube_token.json
```

## Notes & gotchas

- **Uploads default to private.** Change with `post.privacy` in `channel.yaml` or `--privacy` on the CLI.
- **Daily upload caps.** New/unverified channels have low daily upload limits and may have all uploads locked to private until the channel is phone-verified. This is a YouTube account setting, not a bug here.
- **Don't commit the token.** `.yt_token.json` grants posting access to your channel. It's gitignored; keep it that way.
- **"Test users" expiry.** While your OAuth app is in "Testing" mode, refresh tokens can expire after 7 days. For a long-running autopilot, either keep re-authorising or publish the consent screen (no Google review needed for your own use with sensitive scopes if you stay under the user cap).
