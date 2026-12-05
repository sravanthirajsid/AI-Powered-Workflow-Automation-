"""Make ONE long video (about 120 seconds) in two phases, in one Chrome session.

Phase 1 - Google Flow: make an image for EVERY scene of the script
          (New character page -> paste that scene's image prompt -> save scene_01.png, scene_02.png ...)
Phase 2 - Canva AI: upload ALL the images at once, ask for one long video from them, download it
          -> saved in the "videos download" folder (a copy named final.mp4 goes in canva videos/<date>/)

Run:
  python make_video.py --count 6     # first 6 scenes only (good first test)
  python make_video.py               # all scenes in today's script (e.g. 20 scenes = 120 s)

If it stops half way, run the same command again: scenes that already have an image are skipped,
and a Canva video that is already built is reopened so it only needs downloading.
Add --new-canva to forget the old Canva video and build a fresh one from the images.
"""
import argparse
import json
import re
import time

from playwright.sync_api import sync_playwright

from canva_videos import download_design, ensure_auto_save, make_long_video, open_generator
from flow_images import (
    FLOW_URL,
    HERE,
    PROFILE_DIR,
    auto_setup,
    find_script,
    generate_one,
    goto_with_retry,
    try_click,
)
from chatgpt_script import load_config


def scene_image(images_dir, n):
    for ext in (".png", ".jpg", ".webp"):
        f = images_dir / f"scene_{n:02d}{ext}"
        if f.exists():
            return f
    return None


def reset_if_new_story(images_dir, out_dir, title, state):
    """If the images in this folder belong to a different story, clear them and the old Canva video."""
    marker = images_dir / ".story"
    if marker.exists() and marker.read_text(encoding="utf-8") != title:
        print("These images belong to a DIFFERENT story. Clearing them and the old Canva video...")
        for f in images_dir.iterdir():
            if f.is_file():
                f.unlink()
        state["canva_thread_url"] = None
        (out_dir / "final.mp4").unlink(missing_ok=True)
    marker.write_text(title, encoding="utf-8")


def load_state(path):
    state = {"project_url": None, "canva_thread_url": None}
    if path.exists():
        state.update(json.loads(path.read_text(encoding="utf-8")))
    return state


def open_new_character(page, project_url):
    """Go back into the same Flow project and open a fresh New character page (no new project each time)."""
    goto_with_retry(page, project_url)
    time.sleep(4)
    ok = try_click(page, re.compile(r"characters?", re.I), "first", 8000)
    time.sleep(3)
    try_click(page, re.compile(r"new character|add character|create character", re.I), "first", 6000)
    time.sleep(3)
    return ok


MAX_IMAGES = 5  # with many images Canva just assembles a slideshow; with a few it animates them


def speak(dialogue):
    """'Coco: Hello!' -> 'Coco says: "Hello!"' (the form video AI turns into spoken words)."""
    if ":" in dialogue:
        name, text = dialogue.split(":", 1)
        return f'{name.strip()} says: "{text.strip()}"'
    return f'Narrator says: "{dialogue.strip()}"'


def short(text, limit=130):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "..."


def long_video_prompt(title, scenes, seconds_per_scene, with_dialogue):
    notes = []
    for sc in scenes:
        text = short(sc.get("video_prompt", ""))
        if with_dialogue and sc.get("dialogue"):
            text += " " + speak(sc["dialogue"]) + "."
        notes.append(f"{sc['n']}. {text}")
    total = round(len(scenes) * seconds_per_scene)
    return (
        f"Create ONE {total} second vertical animated story video titled '{title}'. Use ALL {len(scenes)} "
        f"attached images as the scenes, in the exact order of their file names (scene_01 first), about "
        f"{seconds_per_scene} seconds each. Bring every image to life: the characters move and act, the camera "
        "moves gently, with smooth transitions and sound. Do NOT make a slideshow, a collage or a montage of "
        "still pictures. Keep the characters and style the same. Scene notes: " + " ".join(notes)
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="path to script.json (default: today's / newest run)")
    ap.add_argument("--count", type=int, default=0, help="how many scenes to use (0 = all of them)")
    ap.add_argument("--new-canva", action="store_true", help="forget the earlier Canva video and build a new one")
    ap.add_argument("--images-only", action="store_true", help="stop after the Flow images (no Canva)")
    ap.add_argument("--with-dialogue", action=argparse.BooleanOptionalAction, default=True,
                    help="put the spoken lines in the video prompt (on by default; --no-with-dialogue turns it off)")
    args = ap.parse_args()

    script_path = find_script(args.script)
    script = json.loads(script_path.read_text(encoding="utf-8"))
    day = script_path.parent.name
    images_dir = HERE / "google flow images" / day
    out_dir = HERE / "canva videos" / day
    images_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_file = out_dir / "state.json"
    state = load_state(state_file)
    if args.new_canva:
        state["canva_thread_url"] = None
        (out_dir / "final.mp4").unlink(missing_ok=True)
    reset_if_new_story(images_dir, out_dir, script.get("title", ""), state)
    final = out_dir / "final.mp4"

    scenes = script["scenes"][: args.count] if args.count else script["scenes"]
    if len(scenes) > MAX_IMAGES and not args.images_only:
        print(f"Using only the first {MAX_IMAGES} of {len(scenes)} scenes: Canva animates a few images well, "
              "but turns many images into a plain slideshow.")
        scenes = scenes[:MAX_IMAGES]
    seconds_per_scene = {"seconds_per_scene": 3, **load_config().get("video", {})}["seconds_per_scene"]
    print(f"{len(scenes)} scenes, about {round(len(scenes) * seconds_per_scene)} seconds of video.")

    def save_state():
        state_file.write_text(json.dumps(state), encoding="utf-8")

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            viewport=None,
            args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        try:
            ensure_auto_save(ctx, day)  # any download from this window is saved in 'videos download'
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            # ---------- Phase 1: all the images in Google Flow ----------
            for sc in scenes:
                n = sc["n"]
                if scene_image(images_dir, n):
                    print(f"Flow: image {n} already exists, skipping")
                    continue
                print(f"\n===== Flow: image {n} of {len(scenes)} =====")
                reused = bool(state["project_url"]) and open_new_character(page, state["project_url"])
                if not reused:
                    goto_with_retry(page, FLOW_URL)
                    auto_setup(page)
                print("Pasting the image prompt in a few seconds (do any NOT FOUND step by hand)...")
                time.sleep(6 if reused else 10)
                generate_one(page, ctx, sc["image_prompt"], images_dir / f"scene_{n:02d}")
                if not state["project_url"]:
                    m = re.match(r"(https://[^/]*flow\.google\.com/project/[0-9a-f-]+)", page.url)
                    if m:
                        state["project_url"] = m.group(1)
                        save_state()

            images = [scene_image(images_dir, sc["n"]) for sc in scenes]
            if not all(images):
                raise SystemExit("Some scene images are missing, so the Canva video can't be built yet.")
            print(f"\nFlow finished: {len(images)} images in {images_dir}")

            if args.images_only:
                print("Images are ready. Run again without --images-only to build the video in Canva.")
                return

            # ---------- Phase 2: one long video in Canva ----------
            if final.exists():
                print("final.mp4 already exists, nothing more to do.")
                return
            canva = ctx.new_page()
            canva.bring_to_front()
            if state["canva_thread_url"]:
                print("\nRe-opening the Canva video that was already built...")
                goto_with_retry(canva, state["canva_thread_url"])
                time.sleep(8)
            else:
                print("\n===== Canva: building the long video =====")
                canva = open_generator(ctx, canva)
                time.sleep(8)
                prompt = long_video_prompt(script.get("title", "My story"), scenes, seconds_per_scene, args.with_dialogue)
                make_long_video(canva, ctx, images, prompt)
                state["canva_thread_url"] = canva.url
                save_state()

            print("\nDownloading the finished video from Canva...")
            saved = download_design(canva, day, final, card_text=script.get("title"))
            if saved:
                print(f"\nFinished. Images: {images_dir}\n          Video:  {saved}")
            else:
                print(
                    "\nThe video is built in Canva but was NOT downloaded. Run the same command again to "
                    "retry the download, or download it by hand while the script is waiting."
                )
        finally:
            ctx.close()


if __name__ == "__main__":
    main()