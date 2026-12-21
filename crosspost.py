"""Cross-poster: copies each new YouTube Short of History Unsolved and Beyond The Stars
to that channel's Instagram (Reel) and Facebook Page (Reel).

How it works
- Every video repo publishes a GitHub Release per Short (tag "short-...") with video.mp4
  and upload_text.txt (title, description, tags). This script reads those public releases.
- Only releases created after START_AT (config.json) are posted, each one only once
  (posted.json remembers them). Nothing is ever deleted or edited.
- Needs ONE secret: META_USER_TOKEN = long-lived user token from the WildFact Poster app
  with pages_show_list, pages_manage_posts, pages_read_engagement, instagram_basic,
  instagram_content_publish and the channel Pages selected. Without it the script does nothing.
- Instagram/Facebook problems never stop the script: it logs and tries again next run
  (max 3 tries per video per platform).
"""
import json
import os
import re
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com/v27.0"
HERE = Path(__file__).parent
CONFIG = json.loads((HERE / "config.json").read_text())
POSTED_FILE = HERE / "posted.json"
GH = "https://api.github.com"
MAX_TRIES = 3


def log(*a):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), *a, flush=True)


def load_posted():
    try:
        return json.loads(POSTED_FILE.read_text())
    except Exception:
        return {}


def save_posted(p):
    POSTED_FILE.write_text(json.dumps(p, indent=1, sort_keys=True) + "\n")


def gh_get(url, **kw):
    h = {"Accept": "application/vnd.github+json"}
    if os.getenv("GITHUB_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    r = requests.get(url, headers=h, timeout=60, **kw)
    r.raise_for_status()
    return r.json()


def parse_upload_text(txt):
    meta, key = {"title": "", "description": "", "tags": []}, None
    buf = {"TITLE": [], "DESCRIPTION": [], "TAGS": []}
    for line in txt.splitlines():
        m = re.match(r"^(TITLE|DESCRIPTION|TAGS):\s*$", line.strip())
        if m:
            key = m.group(1)
            continue
        if key:
            buf[key].append(line)
    meta["title"] = "\n".join(buf["TITLE"]).strip()
    meta["description"] = "\n".join(buf["DESCRIPTION"]).strip()
    meta["tags"] = [t.strip() for t in ",".join(buf["TAGS"]).split(",") if t.strip()]
    return meta


def caption(meta, ch, fb=False):
    title = re.sub(r"#\w+", "", meta["title"]).strip()
    desc = meta["description"].split("\n\n")[0]                     # first paragraph only
    desc = re.sub(r"#\w+", "", desc)
    desc = re.sub(r"(?i)[^.!?]*subscribe[^.!?]*[.!?]?", "", desc).strip()
    tags = list(ch["base_tags"])
    for t in meta["tags"]:
        t = re.sub(r"[^a-z0-9]", "", t.lower())
        if t and t not in tags:
            tags.append(t)
    follow = (f"Follow {ch['name']}" if fb else f"Follow @{ch['instagram']}") + " " + ch["follow_line"]
    parts = [title, desc, follow,
             "📺 Full-length videos on YouTube: " + ch["youtube"],
             "Made with AI tools (script, voice, some pictures).",
             " ".join("#" + t for t in tags[:20])]
    return "\n\n".join(p for p in parts if p)[:2100]


def page_for(user_token, page_name):
    """(page_id, page_token, ig_user_id) for the Page with this name.
    Works with a Page token of that Page (never expires) or with a user token."""
    me = requests.get(f"{GRAPH}/me", timeout=60, params={
        "fields": "id,name,instagram_business_account", "access_token": user_token}).json()
    if me.get("name", "").strip().lower() == page_name.lower():          # it is a Page token
        return me["id"], user_token, (me.get("instagram_business_account") or {}).get("id")
    acc = requests.get(f"{GRAPH}/me/accounts", timeout=60, params={
        "fields": "id,name,access_token,instagram_business_account", "limit": 100,
        "access_token": user_token}).json()
    if "error" in acc:
        raise RuntimeError("token problem: " + str(acc["error"].get("message")))
    for pg in acc.get("data") or []:
        if pg.get("name", "").strip().lower() == page_name.lower():
            return pg["id"], pg.get("access_token"), (pg.get("instagram_business_account") or {}).get("id")
    raise RuntimeError(f"Page '{page_name}' not found for this token (select it when granting the app)")


def instagram_post(video, meta, ch, ig, page_token, user_token, video_url=None):
    size = video.stat().st_size
    up, cid = {}, None
    for attempt in range(2):
        r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption(meta, ch),
            "share_to_feed": "true", "is_ai_generated": "true", "access_token": page_token}).json()
        cid = r.get("id")
        if not cid:
            raise RuntimeError("could not create Instagram post: " + str(r)[:300])
        tok = page_token if attempt == 0 else user_token
        with open(video, "rb") as f:
            up = requests.post(f"https://rupload.facebook.com/ig-api-upload/v27.0/{cid}",
                               headers={"Authorization": f"OAuth {tok}", "offset": "0",
                                        "file_size": str(size)}, data=f, timeout=600).json()
        if up.get("success"):
            break
        log(f"  Instagram upload failed (try {attempt + 1}):", str(up)[:300])
        time.sleep(30)
    if not up.get("success") and video_url:
        # last way: Instagram downloads the video itself from the GitHub release
        real = requests.head(video_url, allow_redirects=True, timeout=60).url
        r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
            "media_type": "REELS", "video_url": real, "caption": caption(meta, ch),
            "share_to_feed": "true", "is_ai_generated": "true", "access_token": page_token}).json()
        cid = r.get("id")
        log("  Instagram try 3 (video_url):", "container OK" if cid else str(r)[:300])
        if cid:
            up = {"success": True}
    if not up.get("success"):
        raise RuntimeError("Instagram upload failed")
    for _ in range(60):
        time.sleep(10)
        st = requests.get(f"{GRAPH}/{cid}", timeout=60, params={
            "fields": "status_code,status", "access_token": page_token}).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError("Instagram processing failed: " + str(st)[:300])
    else:
        raise RuntimeError("Instagram still processing after 10 min")
    for _ in range(3):
        pub = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=60, data={
            "creation_id": cid, "access_token": page_token}).json()
        if pub.get("id"):
            link = requests.get(f"{GRAPH}/{pub['id']}", timeout=60, params={
                "fields": "permalink", "access_token": page_token}).json().get("permalink", "")
            return link or pub["id"]
        log("  Instagram publish try failed:", str(pub)[:300])
        time.sleep(20)
    raise RuntimeError("Instagram publish failed")


def facebook_reel(video, meta, ch, pid, page_token):
    start = requests.post(f"{GRAPH}/{pid}/video_reels", timeout=60, data={
        "upload_phase": "start", "access_token": page_token}).json()
    vid = start.get("video_id")
    if not vid:
        raise RuntimeError("Facebook start failed: " + str(start)[:300])
    with open(video, "rb") as f:
        up = requests.post(f"https://rupload.facebook.com/video-upload/v27.0/{vid}", timeout=600,
                           headers={"Authorization": f"OAuth {page_token}", "offset": "0",
                                    "file_size": str(video.stat().st_size),
                                    "Content-Type": "application/octet-stream"}, data=f).json()
    if not up.get("success"):
        raise RuntimeError("Facebook upload failed: " + str(up)[:300])
    fin = requests.post(f"{GRAPH}/{pid}/video_reels", timeout=120, data={
        "access_token": page_token, "video_id": vid, "upload_phase": "finish",
        "video_state": "PUBLISHED", "description": caption(meta, ch, fb=True)}).json()
    if "error" in fin or not fin.get("success", True):
        raise RuntimeError("Facebook publish failed: " + str(fin)[:300])
    return "https://www.facebook.com/reel/" + str(vid)


def main():
    default_token = os.getenv("META_USER_TOKEN", "").strip()
    dry = os.getenv("DRY_RUN", "") == "1"
    posted = load_posted()
    start_at = CONFIG["start_at"]
    work = []
    for key, ch in CONFIG["channels"].items():
        if not ch.get("enabled"):
            continue
        rels = gh_get(f"{GH}/repos/{ch['repo']}/releases", params={"per_page": 10})
        for rel in sorted(rels, key=lambda r: r.get("published_at") or r["created_at"]):
            if not rel["tag_name"].startswith("short-") or (rel.get("published_at") or rel["created_at"]) < start_at:
                continue
            for plat in ch["platforms"]:
                rec = posted.get(f"{key}/{rel['tag_name']}/{plat}", {})
                if rec.get("done") or rec.get("tries", 0) >= MAX_TRIES:
                    continue
                work.append((key, ch, rel, plat))
    if dry:   # read-only token check, never prints the token
        for key, ch in CONFIG["channels"].items():
            if not ch.get("enabled"):
                continue
            tok = os.getenv(ch.get("token_env", ""), "").strip() or default_token
            if not tok:
                log(f"TOKEN CHECK {key}: no token")
                continue
            try:
                pid, ptok, ig = page_for(tok, ch["page_name"])
                log(f"TOKEN CHECK {key}: page OK ({ch['page_name']}), page token {'OK' if ptok else 'MISSING'}, "
                    f"Instagram {'linked' if ig else 'NOT linked'}")
                d = requests.get(f"{GRAPH}/{pid}", timeout=60, params={
                    "fields": "instagram_business_account{username},connected_instagram_account{username}",
                    "access_token": ptok}).json()
                log(f"  page fields: {str(d)[:300]}")
                ig_id = ch.get("ig_id")
                if ig_id:
                    d2 = requests.get(f"{GRAPH}/{ig_id}", timeout=60, params={
                        "fields": "username", "access_token": ptok}).json()
                    log(f"  instagram {ig_id}: {str(d2)[:300]}")
            except Exception as e:
                log(f"TOKEN CHECK {key}: FAILED - {e}")
    if not work:
        log("Nothing new to post.")
        return
    def token_for(ch):
        return os.getenv(ch.get("token_env", ""), "").strip() or default_token
    pages = {}
    for key, ch, rel, plat in work:
        rid = f"{key}/{rel['tag_name']}/{plat}"
        log(f"{rid}: {rel['name']}")
        assets = {a["name"]: a["browser_download_url"] for a in rel["assets"]}
        if "video.mp4" not in assets or "upload_text.txt" not in assets:
            log("  release has no video/text yet, skipping")
            continue
        meta = parse_upload_text(requests.get(assets["upload_text.txt"], timeout=60).text)
        if dry:
            log("  DRY RUN caption:\n" + caption(meta, ch, fb=(plat == "facebook")))
            continue
        token = token_for(ch)
        if not token:
            log(f"  no token yet ({ch.get('token_env')} / META_USER_TOKEN) - not posted, will try later")
            continue
        rec = posted.setdefault(rid, {})
        rec["tries"] = rec.get("tries", 0) + 1
        try:
            if key not in pages:
                pages[key] = page_for(token, ch["page_name"])
            pid, ptok, ig = pages[key]
            with tempfile.TemporaryDirectory() as td:
                video = Path(td) / "video.mp4"
                with requests.get(assets["video.mp4"], stream=True, timeout=300) as r:
                    r.raise_for_status()
                    with open(video, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                if plat == "instagram":
                    if not ig:
                        raise RuntimeError(f"no Instagram account linked to Page '{ch['page_name']}'")
                    link = instagram_post(video, meta, ch, ig, ptok, token, assets["video.mp4"])
                else:
                    link = facebook_reel(video, meta, ch, pid, ptok)
            rec.update(done=True, link=link, at=datetime.now(timezone.utc).isoformat())
            log(f"  {plat} posted: {link}")
        except Exception as e:
            rec["error"] = str(e)[:300]
            log(f"  {plat} FAILED (try {rec['tries']}/{MAX_TRIES}):", e)
        save_posted(posted)


if __name__ == "__main__":
    main()
