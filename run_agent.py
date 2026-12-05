"""Run the whole agent in order:
   1. ChatGPT writes the story script            (chatgpt_script.py)
   2. Google Flow makes an image for every scene, then Canva builds ONE long video (about 120 s)
                                                  (make_video.py)
   3. (with --voices) the dialogue is spoken, one voice per character, and mixed into the video
                                                  (add_voices.py)

Daily topic: if you do not pass --topic, the agent takes the next unused line from topics.txt.
When topics.txt runs out, ChatGPT is asked for a brand new story that differs from the earlier ones.

Examples:
  python run_agent.py                    # today's topic is picked automatically
  python run_agent.py --topic "a crow who learns to share"
  python run_agent.py --topic "a poor grandfather and his grandson" --language Telugu --count 5
  python run_agent.py --start 2          # skip the ChatGPT step and redo Flow + Canva
  python run_agent.py --dry-run          # just print what it would run

Re-running is safe: today's script is reused, and images/videos that already exist are skipped.
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def run_step(label, args, dry_run):
    print(f"\n=== {label} ===")
    print("   " + " ".join(["python", *args]))
    if dry_run:
        return
    result = subprocess.run([sys.executable, *args], cwd=HERE)
    if result.returncode != 0:
        raise SystemExit(
            f"\nStep failed: {label}.\nFix it and run again - finished work is reused, so it "
            "continues from here (add --start N to skip earlier steps)."
        )
    time.sleep(5)  # let Chrome close completely before the next step opens it


def used_topics():
    return {f.read_text(encoding="utf-8").strip() for f in (HERE / "runs").glob("*/topic.txt")}


def previous_titles(limit=15):
    titles = []
    for f in sorted((HERE / "runs").glob("*/script.json"))[-limit:]:
        try:
            titles.append(json.loads(f.read_text(encoding="utf-8")).get("title", ""))
        except Exception:
            pass
    return [t.replace('"', "'") for t in titles if t]


def pick_topic(given):
    """--topic if given, else the next unused line of topics.txt, else let ChatGPT invent one."""
    if given:
        return given, "given on the command line"
    topics_file = HERE / "topics.txt"
    if topics_file.exists():
        used = used_topics()
        for line in topics_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and line not in used:
                return line, "topics.txt"
    topic = "a brand new original story with a good moral that children will enjoy"
    titles = previous_titles()
    if titles:
        topic += ". It must be different from these earlier stories: " + "; ".join(titles)
    return topic, "ChatGPT's own idea (topics.txt is empty or used up)"


def reset_today(images_dir, videos_dir):
    """A new story needs new images and a new Canva video, so clear today's old ones."""
    for folder in (images_dir, videos_dir):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            print(f"Cleared the old {folder.parent.name}/{folder.name} (it belonged to the previous story)")


def count_files(folder, patterns):
    return sum(len(list(folder.glob(p))) for p in patterns) if folder.exists() else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default=None, help="story topic (default: next one from topics.txt)")
    ap.add_argument("--language", default="English")
    ap.add_argument("--style", default="3D animated, warm colours, Indian village setting")
    ap.add_argument("--duration", type=int, default=None, help="video length in seconds (default 120, see config.toml)")
    ap.add_argument("--count", type=int, default=0, help="use only the first N scenes (0 = all; try 6 first)")
    ap.add_argument("--with-dialogue", action="store_true", help="add the dialogue to the video prompt")
    ap.add_argument("--builder", choices=["slideshow", "canva"], default="canva",
                    help="canva = Canva AI makes the video, then the voices are added (default); slideshow = FFmpeg from the images")
    ap.add_argument("--voices", action="store_true", help="add our own text-to-speech voices (on by default only for the slideshow builder)")
    ap.add_argument("--no-voices", action="store_true", help="skip the spoken dialogue (voices are ON by default)")
    ap.add_argument("--new-script", action="store_true", help="write a new script even if today's exists")
    ap.add_argument("--start", type=int, choices=[1, 2], default=1, help="start at this step")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    args.voices = args.voices or (args.builder == "slideshow" and not args.no_voices)

    today = dt.date.today().isoformat()
    script_file = HERE / "runs" / today / "script.json"
    images_dir = HERE / "google flow images" / today
    videos_dir = HERE / "canva videos" / today

    # 1. ChatGPT script
    if args.start <= 1:
        if script_file.exists() and not args.new_script:
            print(f"Step 1 skipped: today's script already exists ({script_file}). Use --new-script to replace it.")
        else:
            topic, source = pick_topic(args.topic)
            print(f"Today's topic ({source}):\n   {topic}")
            run_step(
                "Step 1/2: ChatGPT writes the script",
                ["chatgpt_script.py", "--topic", topic, "--language", args.language, "--style", args.style]
                + (["--duration", str(args.duration)] if args.duration else []),
                args.dry_run,
            )
            if not args.dry_run:
                (HERE / "runs" / today / "topic.txt").write_text(topic, encoding="utf-8")
                reset_today(images_dir, videos_dir)

    if not args.dry_run and not script_file.exists():
        raise SystemExit(f"No script found at {script_file}. Run step 1 first.")

    # 2. Flow makes the images (and, with --builder canva, Canva builds the video)
    cmd = ["make_video.py"] + (["--count", str(args.count)] if args.count else [])
    if args.builder == "slideshow":
        cmd.append("--images-only")
        run_step("Step 2/3: Google Flow makes the images", cmd, args.dry_run)
        # 3. FFmpeg builds the long video from the images (+ voices)
        sl = ["slideshow.py"] + (["--count", str(args.count)] if args.count else [])
        if args.voices:
            sl += ["--voices", "--language", args.language]
        run_step("Step 3/3: FFmpeg builds the video", sl, args.dry_run)
    else:
        run_step("Step 2/2: Flow images and Canva video", cmd, args.dry_run)
        if args.voices:
            run_step("Step 3 (optional): voices for the dialogue", ["add_voices.py", "--language", args.language], args.dry_run)

    if not args.dry_run:
        final = videos_dir / "final.mp4"
        n_img = count_files(images_dir, ["*.png", "*.jpg", "*.webp"])
        print(f"\nAll steps finished. Images: {n_img} in {images_dir}")
        print(f"Final video: {final if final.exists() else 'not downloaded yet - see the messages above'}")


if __name__ == "__main__":
    main()