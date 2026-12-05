"""Upload a video to YouTube as private and schedule it to go public at publish_time.

Setup (once):
  pip install google-api-python-client google-auth-oauthlib
  Put your OAuth client file from Google Cloud Console next to this script as client_secret.json
  (YouTube Data API v3 enabled, OAuth client type "Desktop app").
  The first run opens a browser to log in; after that token.json is reused.

Usage:
  Demo (uploads right now, no schedule, private by default):
    python upload_youtube.py --video test.mp4 --title "Test"
  Choose visibility:  --privacy private | unlisted | public
  Scheduled (9 PM from config.toml):
    python upload_youtube.py --video final.mp4 --title "My story" --schedule
"""
import argparse
import datetime as dt
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

HERE = Path(__file__).parent
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def load_config():
    with open(HERE / "config.toml", "rb") as f:
        return tomllib.load(f)


def get_service():
    token_path = HERE / "token.json"
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(HERE / "client_secret.json"), SCOPES
            )
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def next_publish_time(cfg):
    """Today's publish_time in the configured timezone; tomorrow if it's too close or past."""
    tz = ZoneInfo(cfg["schedule"]["timezone"])
    hh, mm = map(int, cfg["schedule"]["publish_time"].split(":"))
    now = dt.datetime.now(tz)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= now + dt.timedelta(minutes=15):
        target += dt.timedelta(days=1)
    return target


def upload(service, cfg, video, title, description, tags, privacy, publish_at=None):
    yt = cfg["youtube"]
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": yt["category_id"],
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": yt["made_for_kids"],
            "containsSyntheticMedia": yt["synthetic_media"],
        },
    }
    if publish_at:
        body["status"]["privacyStatus"] = "private"  # required for scheduled publishing
        body["status"]["publishAt"] = publish_at.astimezone(dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    media = MediaFileUpload(video, chunksize=8 * 1024 * 1024, resumable=True)
    request = service.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Uploaded {int(status.progress() * 100)}%")
    return response


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--description", default="")
    p.add_argument("--tags", default="")
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    p.add_argument("--schedule", action="store_true", help="publish at publish_time in config.toml")
    args = p.parse_args()

    cfg = load_config()
    tags = [t.strip() for t in args.tags.split(",") if t.strip()] or cfg["youtube"]["default_tags"]
    publish_at = next_publish_time(cfg) if args.schedule else None

    resp = upload(
        get_service(), cfg, args.video, args.title, args.description, tags, args.privacy, publish_at
    )
    print(f"Done. Video id: {resp['id']}")
    if publish_at:
        print(f"Scheduled to publish at {publish_at.isoformat()}")
    else:
        print(f"Uploaded now as {args.privacy}. Check YouTube Studio -> Content.")


if __name__ == "__main__":
    main()

