"""Step 3: speak the dialogue and add it to the finished video.

What it does
  1. reads the dialogue of every scene from script.json  ("Coco: Hello friend!")
  2. turns each line into speech with a free text-to-speech voice (one voice per character)
  3. places every line at the start of its scene and mixes the voices into the video
  -> videos download/<video name>_with_voice.mp4

Setup (once):
  pip install edge-tts
  winget install Gyan.FFmpeg        (then close and reopen PowerShell so 'ffmpeg' is found)

Run:
  python add_voices.py --language English
  python add_voices.py --language Telugu
Check the voices with:  python -m edge_tts --list-voices
"""
import argparse
import asyncio
import json
import subprocess
import time
from pathlib import Path

from flow_images import HERE, find_script

# one voice per character, handed out in order of appearance (edit to taste)
VOICES = {
    "english": ["en-US-AriaNeural", "en-US-GuyNeural", "en-US-AnaNeural", "en-IN-NeerjaNeural"],
    "telugu": ["te-IN-ShrutiNeural", "te-IN-MohanNeural"],
}


def run(cmd):
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise SystemExit(
            f"'{cmd[0]}' was not found. Install FFmpeg with:  winget install Gyan.FFmpeg\n"
            "then CLOSE and reopen PowerShell, and check with:  ffmpeg -version"
        )
    if result.returncode != 0:
        raise SystemExit(f"Command failed: {' '.join(cmd[:3])} ...\n{result.stderr[-600:]}")
    return result.stdout


def duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)])
    return float(out.strip())


def has_audio(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)])
    return bool(out.strip())


def synthesize(text, voice, path):
    """Text -> speech file. (Kept separate so it is easy to swap for another voice service.)"""
    try:
        import edge_tts
    except ImportError:
        raise SystemExit("The voice library is not installed. Run:  pip install edge-tts")
    try:
        asyncio.run(edge_tts.Communicate(text, voice).save(str(path)))
    except Exception as e:
        raise SystemExit(
            f"Could not make the voice for: {text!r}\nReason: {e}\n"
            "Check your internet connection, and that the voice name exists:  python -m edge_tts --list-voices"
        )


def split_line(dialogue):
    """'Coco: Hello!' -> ('Coco', 'Hello!').  No name -> ('Narrator', whole text)."""
    if ":" in dialogue:
        name, text = dialogue.split(":", 1)
        if 0 < len(name.strip()) <= 30:
            return name.strip(), text.strip()
    return "Narrator", dialogue.strip()


def fit_to_scene(raw, out, scene_len):
    """Pad with silence up to the scene length; speed the line up (max 1.6x) if it is too long."""
    d = duration(raw)
    filters = []
    if d > scene_len:
        filters.append(f"atempo={min(d / scene_len, 1.6):.3f}")
    filters.append(f"apad=whole_dur={scene_len:.3f}")
    run(["ffmpeg", "-y", "-i", str(raw), "-af", ",".join(filters), "-t", f"{scene_len:.3f}",
         "-ar", "44100", "-ac", "2", str(out)])


def build_voice_track(scenes, voices, work, scene_len, synth=synthesize):
    voice_of = {}  # character name -> voice, handed out in order of appearance
    parts = []
    for sc in scenes:
        n = sc["n"]
        part = work / f"part_{n:02d}.wav"
        dialogue = (sc.get("dialogue") or "").strip()
        if dialogue:
            name, text = split_line(dialogue)
            voice = voice_of.setdefault(name, voices[len(voice_of) % len(voices)])
            raw = work / f"line_{n:02d}.mp3"
            print(f"  scene {n}: {name} ({voice}): {text}")
            synth(text, voice, raw)
            fit_to_scene(raw, part, scene_len)
        else:
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{scene_len:.3f}", str(part)])
        parts.append(part)

    listing = work / "parts.txt"
    listing.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    track = work / "voice_track.wav"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(track)])
    return track


def mix_into_video(video, track, out):
    if has_audio(video):  # keep Canva's music quietly under the voices
        run(["ffmpeg", "-y", "-i", str(video), "-i", str(track), "-filter_complex",
             "[0:a]volume=0.25[bg];[bg][1:a]amix=inputs=2:duration=first:normalize=0[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)])
    else:
        run(["ffmpeg", "-y", "-i", str(video), "-i", str(track), "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)])


def find_video(arg, out_dir):
    """--video if given, else the newest video in "videos download", else final.mp4, else Downloads."""
    if arg:
        return Path(arg)
    saved = HERE / "videos download"
    mine = [f for f in saved.glob("*.mp4") if "with_voice" not in f.name] if saved.exists() else []
    if mine:
        newest = max(mine, key=lambda f: f.stat().st_mtime)
        print(f"Using the newest video in 'videos download': {newest.name}")
        return newest
    final = out_dir / "final.mp4"
    if final.exists():
        return final
    downloads = Path.home() / "Downloads"
    recent = [f for f in downloads.glob("*.mp4") if time.time() - f.stat().st_mtime < 24 * 3600]
    if recent:
        newest = max(recent, key=lambda f: f.stat().st_mtime)
        print(f"final.mp4 not found, using the newest video in Downloads:\n  {newest}\n"
              "(if that is the wrong one, run again with --video \"path\\to\\video.mp4\")")
        return newest
    here = sorted(out_dir.glob("*.mp4"), key=lambda f: f.stat().st_mtime)
    return here[-1] if here else final


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="path to script.json (default: today's / newest run)")
    ap.add_argument("--language", default="English", help="English or Telugu (picks the voices)")
    ap.add_argument("--video", help="video to add voices to (default: canva videos/<date>/final.mp4)")
    args = ap.parse_args()

    voices = VOICES.get(args.language.lower())
    if not voices:
        raise SystemExit(f"No voices set for '{args.language}'. Add them to VOICES at the top of add_voices.py.")

    script_path = find_script(args.script)
    script = json.loads(script_path.read_text(encoding="utf-8"))
    out_dir = HERE / "canva videos" / script_path.parent.name
    video = find_video(args.video, out_dir)
    if not video.exists():
        raise SystemExit(
            f"No video found in 'videos download', {out_dir} or your Downloads folder.\n"
            "Easiest fix: build the video (with voices) from your images:  python slideshow.py --voices\n"
            "Or download the video from Canva by hand and run again, or pass its path with --video."
        )

    scenes = script["scenes"]
    # use as many scenes as the video really has images for (a short trial uses the first few)
    done_images = HERE / "google flow images" / script_path.parent.name
    scenes = [s for s in scenes if any((done_images / f"scene_{s['n']:02d}{e}").exists() for e in (".png", ".jpg", ".webp"))] or scenes

    scene_len = duration(video) / len(scenes)  # the scenes are about the same length in the video
    print(f"Video is {duration(video):.1f} s, {len(scenes)} scenes, about {scene_len:.1f} s each.")
    if scene_len < 1:
        print(
            "WARNING: the video is short for this many dialogue lines, so the voices will be sped up and "
            "may be cut off.\n  Canva limits how long its video can be. Use fewer scenes "
            "(for example --duration 15 when writing the script) or shorter dialogue."
        )

    work = out_dir / "voice_work"
    work.mkdir(exist_ok=True)
    track = build_voice_track(scenes, voices, work, scene_len)
    saved_dir = HERE / "videos download"
    saved_dir.mkdir(exist_ok=True)
    out = saved_dir / f"{video.stem}_with_voice.mp4"  # finished videos all live in 'videos download'
    mix_into_video(video, track, out)
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()