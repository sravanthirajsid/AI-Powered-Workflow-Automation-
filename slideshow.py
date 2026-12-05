"""Build the long video on your own computer with FFmpeg - no Canva or Flow video limits.

Every Flow image becomes a few seconds of gentle zoom with fade transitions.
Optional: voices for the dialogue (one voice per character) and background music.

Run:
  python slideshow.py                                  # today's images, silent
  python slideshow.py --voices --language English      # + spoken dialogue
  python slideshow.py --voices --language Telugu --music "music\\song.mp3"
Music: drop ONE mp3/wav/m4a file into a folder called "music" and it is used automatically.

Setup: FFmpeg installed (winget install Gyan.FFmpeg); for --voices also: pip install edge-tts
Result: videos download/<date>_slideshow.mp4
"""
import argparse
import json
import tomllib
from pathlib import Path

import add_voices
from flow_images import HERE, find_script

W, H, FPS = 1080, 1920, 30   # vertical video, like Shorts
FADE = 0.4                   # seconds of fade at the start and end of every scene
ZOOM_SPEED = 0.0006


def run(cmd):
    return add_voices.run(cmd)


def find_image(images_dir, n):
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        f = images_dir / f"scene_{n:02d}{ext}"
        if f.exists():
            return f
    return None


def make_clip(image, out, seconds, zoom_in):
    """One image -> a short clip with a slow zoom in (or out) and a fade at each end."""
    frames = int(seconds * FPS)
    z = f"min(zoom+{ZOOM_SPEED},1.25)" if zoom_in else f"if(eq(on,0),1.25,max(zoom-{ZOOM_SPEED},1.0))"
    vf = (
        f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
        f"fade=t=in:st=0:d={FADE},fade=t=out:st={seconds - FADE}:d={FADE},format=yuv420p"
    )
    run(["ffmpeg", "-y", "-i", str(image), "-vf", vf, "-t", str(seconds),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out)])


def find_music(arg):
    if arg:
        return Path(arg)
    folder = HERE / "music"
    if folder.exists():
        found = sorted(f for f in folder.iterdir() if f.suffix.lower() in (".mp3", ".wav", ".m4a"))
        if found:
            return found[0]
    return None


def mux(video, voice, music, total, out):
    """Put the voices and/or music under the silent video."""
    cmd = ["ffmpeg", "-y", "-i", str(video)]
    if voice:
        cmd += ["-i", str(voice)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]

    if voice and music:
        graph = "[2:a]volume=0.15[m];[1:a][m]amix=inputs=2:duration=first:normalize=0[a]"
    elif voice:
        graph = "[1:a]anull[a]"
    elif music:
        graph = "[1:a]volume=0.3[a]"
    else:
        run(["ffmpeg", "-y", "-i", str(video), "-c", "copy", str(out)])
        return
    cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
            "-t", f"{total:.3f}", str(out)]
    run(cmd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="path to script.json (default: today's / newest run)")
    ap.add_argument("--count", type=int, default=0, help="use only the first N scenes (0 = all)")
    ap.add_argument("--seconds", type=float, default=None, help="seconds per scene (default from config.toml)")
    ap.add_argument("--voices", action="store_true", help="speak the dialogue (needs edge-tts)")
    ap.add_argument("--language", default="English", help="English or Telugu (picks the voices)")
    ap.add_argument("--music", help="music file (default: the first file in the music folder)")
    args = ap.parse_args()

    cfg = {"seconds_per_scene": 3}
    try:
        cfg.update(tomllib.load(open(HERE / "config.toml", "rb")).get("video", {}))
    except FileNotFoundError:
        pass
    seconds = args.seconds or cfg["seconds_per_scene"]

    script_path = find_script(args.script)
    script = json.loads(script_path.read_text(encoding="utf-8"))
    day = script_path.parent.name
    images_dir = HERE / "google flow images" / day
    scenes = script["scenes"][: args.count] if args.count else script["scenes"]
    scenes = [s for s in scenes if find_image(images_dir, s["n"])]
    if not scenes:
        raise SystemExit(f"No scene images found in {images_dir}. Run: python make_video.py --images-only")

    total = len(scenes) * seconds
    print(f"{len(scenes)} images x {seconds} s = {total:.0f} seconds of video")

    work = HERE / "videos download" / "slideshow_work"
    work.mkdir(parents=True, exist_ok=True)

    clips = []
    for i, sc in enumerate(scenes):
        clip = work / f"clip_{sc['n']:02d}.mp4"
        print(f"  scene {sc['n']}: making the clip...")
        make_clip(find_image(images_dir, sc["n"]), clip, seconds, zoom_in=(i % 2 == 0))
        clips.append(clip)

    listing = work / "clips.txt"
    listing.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips), encoding="utf-8")
    silent = work / "silent.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(silent)])

    voice = None
    if args.voices:
        voices = add_voices.VOICES.get(args.language.lower())
        if not voices:
            raise SystemExit(f"No voices set for '{args.language}'. Add them to VOICES in add_voices.py.")
        print("Making the voices...")
        voice = add_voices.build_voice_track(scenes, voices, work, seconds, synth=add_voices.synthesize)

    music = find_music(args.music)
    if music:
        print(f"Background music: {music.name}")

    out_dir = HERE / "videos download"
    out = out_dir / f"{day}_slideshow.mp4"
    mux(silent, voice, music, total, out)
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()