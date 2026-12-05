"""Step 1: open ChatGPT in the saved browser profile, type the story prompt, save the script.

Run:
  python chatgpt_script.py --topic "a crow who learns to share"
Output:
  runs/<today>/script.json   (and chatgpt_reply.txt = the page text, for debugging)

Notes:
- Run browser_login.py first (log in once). Close other Chrome windows that use browser_profile.
- The reply is found by looking for the JSON script in the page text, so it does not depend on
  ChatGPT's internal element names.
"""
import argparse
import datetime as dt
import json
import math
import time
import tomllib
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
PROFILE_DIR = HERE / "browser_profile"

PROMPT_BOX = '#prompt-textarea, div[contenteditable="true"], textarea'
SEND_BUTTON = '[data-testid="send-button"], button[aria-label*="Send" i]'


def load_config():
    with open(HERE / "config.toml", "rb") as f:
        return tomllib.load(f)


def build_prompt(topic, language, n_scenes, clip_seconds, style):
    # One single line on purpose: a line break could send the message too early.
    return (
        f"You are a writer for short vertical story videos (9:16). Write a story about: {topic}. "
        f"Language of the dialogue: {language}. "
        f"The video has exactly {n_scenes} scenes, each scene is one {clip_seconds}-second clip, "
        f"so keep dialogue to at most {max(3, round(clip_seconds * 2.2))} words per scene. "
        f"Every image_prompt must be in this visual style: {style}. "
        "Each scene's dialogue is written as the speaker's name, a colon, then the line "
        "(for example Grandfather: ...). "
        "Use at most 3 characters and describe each character's look in one fixed sentence "
        "so they look the same in every scene. "
        "Reply with ONLY one JSON object and nothing else, in this exact shape: "
        '{"title": "...", "description": "...", "tags": ["..."], '
        '"characters": [{"name": "...", "look": "..."}], '
        '"scenes": [{"n": 1, "image_prompt": "...", "video_prompt": "...", "dialogue": "..."}]}. '
        "image_prompt describes the still image for the scene, video_prompt describes the motion "
        "and camera, and dialogue is what is spoken. Repeat the character looks inside each prompt."
    )


def goto_with_retry(page, url, tries=2):
    """Open a page without waiting for every last resource; try again once if it times out."""
    for attempt in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90_000)
            return
        except Exception as e:
            print(f"  could not open {url} (try {attempt + 1}/{tries}): {type(e).__name__}")
    raise SystemExit(
        f"Could not open {url}. Check your internet connection, close all Chrome windows "
        "(Task Manager -> End task), and try again."
    )


def find_script_json(text):
    """Return the last complete JSON object in `text` that is a real script.

    The page also contains our own prompt, which has a template with "..." placeholders,
    so objects whose image_prompt is empty or "..." are ignored.
    """
    decoder = json.JSONDecoder()
    found = None
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        scenes = obj.get("scenes") if isinstance(obj, dict) else None
        if (
            isinstance(scenes, list)
            and scenes
            and all(
                isinstance(s, dict) and str(s.get("image_prompt", "...")).strip() not in ("", "...")
                for s in scenes
            )
        ):
            found = obj
    return found


def page_text(page):
    return page.evaluate("() => (document.querySelector('main') || document.body).innerText")


def ask_chatgpt(prompt, timeout_s=300):
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            viewport=None,
            args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        text = ""
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            goto_with_retry(page, "https://chatgpt.com/")
            box = page.locator(PROMPT_BOX).first  # a locator re-finds the box if the page redraws
            try:
                box.wait_for(state="visible", timeout=45_000)
            except PWTimeout:
                shot = HERE / "debug_chatgpt.png"
                page.screenshot(path=str(shot))
                print(f"Page URL:   {page.url}")
                print(f"Page title: {page.title()}")
                raise SystemExit(
                    f"Could not find the ChatGPT prompt box. A screenshot was saved to {shot}. "
                    "Look at it: if it shows a login or 'verify you are human' page, run "
                    "browser_login.py and finish that first."
                )

            time.sleep(3)  # let the page finish loading, otherwise typed text can be lost
            box.click()
            page.keyboard.type(prompt, delay=4)  # real key presses, works with ChatGPT's editor
            time.sleep(1)

            typed = box.evaluate("el => (el.value || el.innerText || '').length")
            print(f"Typed {typed} characters into the prompt box.")
            if typed < 50:
                shot = HERE / "debug_chatgpt.png"
                page.screenshot(path=str(shot))
                raise SystemExit(
                    f"The text did not appear in the box. Screenshot saved to {shot}. "
                    "Close any popup on the ChatGPT page and try again."
                )
            page.keyboard.press("Enter")
            time.sleep(3)

            # if the text is still in the box, Enter did not send it: click the send button
            left = box.evaluate("el => (el.value || el.innerText || '').length")
            if left > 50:
                print("Enter did not send the message, clicking the send button instead.")
                send = page.locator(SEND_BUTTON).first
                if send.count():
                    send.click()
                else:
                    print("Could not find the send button.")

            print("Message sent. Waiting for ChatGPT's reply (up to 5 minutes)...")
            deadline = time.time() + timeout_s
            polls = 0
            while time.time() < deadline:
                time.sleep(3)
                polls += 1
                text = page_text(page)
                # a complete, valid script in the page means the reply has finished
                if find_script_json(text) is not None:
                    return text
                if polls % 10 == 0:
                    print("  still waiting...")

            shot = HERE / "debug_chatgpt.png"
            page.screenshot(path=str(shot))
            (HERE / "debug_chatgpt_page.txt").write_text(text, encoding="utf-8")
            raise SystemExit(
                "No complete script appeared in ChatGPT's reply. Saved debug_chatgpt.png and "
                "debug_chatgpt_page.txt - paste the text file's content to Claude."
            )
        finally:
            ctx.close()


def parse_script(text):
    script = find_script_json(text)
    if script is None:
        raise ValueError("no complete script JSON found")
    return script


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="a short story with a good moral")
    ap.add_argument("--language", default="English")
    ap.add_argument("--duration", type=int, default=None, help="video length in seconds (default from config.toml)")
    ap.add_argument("--scenes", type=int, default=None, help="number of scenes (default: duration / seconds per scene)")
    ap.add_argument("--style", default="3D animated, warm colours, Indian village setting")
    args = ap.parse_args()

    video = {"target_seconds": 15, "seconds_per_scene": 3, **load_config().get("video", {})}
    duration = args.duration or video["target_seconds"]
    seconds = video["seconds_per_scene"]
    n_scenes = args.scenes or (None if args.duration else video.get("scenes")) or math.ceil(duration / seconds)
    print(f"Writing a {duration}-second story with {n_scenes} scenes of about {seconds} seconds.")

    prompt = build_prompt(args.topic, args.language, n_scenes, seconds, args.style)
    reply = ask_chatgpt(prompt)

    # save the raw page text first, so nothing is lost even if reading it fails
    out_dir = HERE / "runs" / dt.date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "chatgpt_reply.txt").write_text(reply, encoding="utf-8")

    try:
        script = parse_script(reply)
    except Exception as e:
        raise SystemExit(
            f"Could not read ChatGPT's reply as JSON ({e}). The raw text is saved in "
            f"{out_dir / 'chatgpt_reply.txt'} - open it, or paste it to me."
        )

    scenes = script["scenes"]
    for i, scene in enumerate(scenes, 1):
        scene.setdefault("n", i)
    if len(scenes) > n_scenes:
        print(f"ChatGPT wrote more than {n_scenes} scenes; keeping the first {n_scenes}.")
        script["scenes"] = scenes[:n_scenes]

    out_file = out_dir / "script.json"
    out_file.write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(script['scenes'])} scenes to {out_file}")
    print(f"Title: {script.get('title')}")


if __name__ == "__main__":
    main()