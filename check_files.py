"""Checks that every project file in this folder is the LATEST version.

Run:  python check_files.py
It lists each file as OK, OUTDATED (an older copy - download the newest one) or MISSING.
"""
from pathlib import Path

HERE = Path(__file__).parent

# file -> pieces of text only the latest version contains
EXPECTED = {
    "chatgpt_script.py": ["--style", "--duration", "find_script_json", "goto_with_retry"],
    "flow_images.py": ["close_voice_dialog", "click_bar_arrow", "goto_with_retry", "google flow images"],
    "canva_videos.py": ["ensure_auto_save", "make_long_video", "answer_canva_questions", "send_files_by_event"],
    "make_video.py": ["--new-canva", "ensure_auto_save", "--images-only", "MAX_IMAGES"],
    "add_voices.py": ["videos download", "find_video", "build_voice_track"],
    "slideshow.py": ["make_clip", "mux"],
    "run_agent.py": ["--builder", "pick_topic", "--no-voices"],
    "upload_youtube.py": ["--schedule", "--privacy"],
    "browser_login.py": ["canva.com"],
    "config.toml": ["[video]", "[youtube]"],
    "topics.txt": ["crow"],
}

problems = 0
for name, markers in EXPECTED.items():
    f = HERE / name
    if not f.exists():
        print(f"MISSING   {name}")
        problems += 1
        continue
    text = f.read_text(encoding="utf-8", errors="ignore")
    missing = [m for m in markers if m not in text]
    if missing:
        print(f"OUTDATED  {name}   (older copy - it lacks: {', '.join(missing)})")
        problems += 1
    else:
        print(f"OK        {name}")

print()
if problems:
    print(f"{problems} file(s) need the newest version. Download them again and replace the old ones.")
else:
    print("All files are up to date.")