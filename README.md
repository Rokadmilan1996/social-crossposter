# social-crossposter

Copies each new YouTube Short of **History Unsolved** and **Beyond The Stars** to the channel's
Instagram (Reel) and Facebook Page (Reel), with an AI-made label.

- Source: the public GitHub Releases of the video repos (`video.mp4` + `upload_text.txt`).
- Runs every 30 minutes (and by hand). Posts each Short once; up to 3 tries per platform.
- Needs one secret: `META_USER_TOKEN` (long-lived user token of the WildFact Poster Meta app
  with the channel Pages selected). Without it, nothing is posted.
- `config.json`: channels, Page names, Instagram usernames, start date.
- `posted.json`: what was posted (written by the bot).
