"""Step 2: take each scene's image_prompt from script.json and generate the images in Google Flow.

The agent opens Flow, clicks "New project", then "Character" (the New character page), pastes
the first character's description from script.json into the "Describe character" bar at the
bottom, clicks Generate and saves the image. If a click fails it says so and you do that step by
hand, then press Enter. Add --scenes to also generate the scene images afterwards.

Run:
  python flow_images.py                              # uses today's runs/<date>/script.json
  python flow_images.py --script runs/2026-11-27/script.json
  python flow_images.py --pause                      # wait for Enter after the auto setup
  python flow_images.py --inspect                    # saves a list of the page's buttons/boxes

Close other Chrome windows that use browser_profile before running.
"""
import argparse
import datetime as dt
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
PROFILE_DIR = HERE / "browser_profile"
FLOW_URL = "https://labs.google/fx/tools/flow"

# If Flow changes its page, these are the only things to update.
PROMPT_BOX = 'textarea, div[contenteditable="true"], [role="textbox"]'
GENERATE_BUTTON = re.compile(r"generate", re.I)

INSPECT_JS = """() => [...document.querySelectorAll(
  'button, [role=button], textarea, input, [contenteditable=true], [role=textbox]')]
  .filter(e => e.offsetParent !== null)
  .map(e => ({
    tag: e.tagName, role: e.getAttribute('role'), aria: e.getAttribute('aria-label'),
    placeholder: e.getAttribute('placeholder'), text: (e.innerText || '').trim().slice(0, 60)
  }))"""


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


def find_script(arg):
    """--script path if given, else today's script.json, else the newest one in runs/."""
    if arg:
        return Path(arg)
    today = HERE / "runs" / dt.date.today().isoformat() / "script.json"
    if today.exists():
        return today
    found = sorted((HERE / "runs").glob("*/script.json"))
    if found:
        print(f"No script for today, using the newest one: {found[-1]}")
        return found[-1]
    raise SystemExit(
        "No script.json found in the runs folder. Run chatgpt_script.py first and wait until it "
        'prints "Saved 5 scenes to ...".'
    )


def visible_imgs(page):
    return page.evaluate(
        "() => [...document.images].filter(i => i.naturalWidth > 300 && i.src).map(i => i.src)"
    )


def save_image(page, ctx, src, out_base):
    """Download the image if possible, otherwise screenshot it. Returns the saved path."""
    try:
        resp = ctx.request.get(src)
        if resp.ok:
            ctype = resp.headers.get("content-type", "")
            ext = ".jpg" if "jpeg" in ctype else ".webp" if "webp" in ctype else ".png"
            path = out_base.with_suffix(ext)
            path.write_bytes(resp.body())
            return path
    except Exception:
        pass
    path = out_base.with_suffix(".png")
    page.locator(f"img[src={json.dumps(src)}]").first.screenshot(path=str(path))
    return path


def dump_page(page, name):
    """Save a list of the page's visible buttons/boxes plus a screenshot, for debugging."""
    try:
        items = page.evaluate(INSPECT_JS)
        (HERE / f"{name}.txt").write_text(
            "\n".join(json.dumps(i, ensure_ascii=False) for i in items), encoding="utf-8"
        )
        page.screenshot(path=str(HERE / f"{name}.png"))
        print(f"  (saved {name}.txt and {name}.png for debugging)")
    except Exception as e:
        print(f"  (could not save debug info: {e})")


def try_click(page, pattern, which="first", timeout=4000):
    """Click the first visible button / link / text matching `pattern`. True if clicked."""
    for loc in (
        page.get_by_role("button", name=pattern),
        page.get_by_role("link", name=pattern),
        page.get_by_text(pattern),
    ):
        try:
            el = loc.first if which == "first" else loc.last
            el.wait_for(state="visible", timeout=timeout)
            el.click()
            return True
        except Exception:
            continue
    return False


def auto_setup(page):
    """Open a new Flow project, then go to the Character page (New character)."""
    def report(label, ok):
        print(f"  {label}: {'clicked' if ok else 'NOT FOUND (do this one by hand)'}")

    time.sleep(4)  # let Flow finish loading
    try_click(page, re.compile(r"create with flow", re.I), "first", 3000)  # only on the landing page
    time.sleep(2)
    report("New project", try_click(page, re.compile(r"new project", re.I), "first", 10000))
    time.sleep(4)
    dump_page(page, "flow_step1_new_project")

    report("Character", try_click(page, re.compile(r"characters?", re.I), "first", 10000))
    time.sleep(3)
    dump_page(page, "flow_step2_character")

    # the "New character" page may open straight away; if there is a New character button, click it
    if try_click(page, re.compile(r"new character|add character|create character", re.I), "first", 4000):
        print("  New character: clicked")
        time.sleep(3)
    dump_page(page, "flow_step3_new_character_page")


def prompt_box(page):
    """The 'Describe character' bar if we can find it, otherwise the last text box on the page."""
    for pat in (r"describe character", r"descri", r"character", r"prompt"):
        for loc in (
            page.get_by_placeholder(re.compile(pat, re.I)),
            page.get_by_role("textbox", name=re.compile(pat, re.I)),
        ):
            if loc.count():
                print(f"  typing into the box that matches '{pat}'")
                return loc.last
    print("  typing into the last text box on the page")
    return page.locator(PROMPT_BOX).last


def close_voice_dialog(page):
    """If the 'Select a voice' pop-up opened by accident, close it."""
    try:
        loc = page.get_by_text(re.compile(r"select a voice", re.I)).first
        if loc.count() and loc.is_visible():
            page.keyboard.press("Escape")
            time.sleep(1)
            if loc.count() and loc.is_visible():
                try_click(page, re.compile(r"^\s*(close|cancel)\s*$", re.I), "first", 1500)
            print("  closed the 'Select a voice' pop-up")
            return True
    except Exception:
        pass
    return False


def click_bar_arrow(page, box):
    """Click the round arrow button: the last button in the bar that holds the text box."""
    try:
        handle = page.evaluate_handle(
            """(el) => {
                let n = el;
                for (let i = 0; i < 8 && n; i++) {
                    n = n.parentElement;
                    if (!n) break;
                    const b = [...n.querySelectorAll('button')].filter(x => x.offsetParent !== null);
                    if (b.length >= 2) return b[b.length - 1];
                }
                return null;
            }""",
            box.element_handle(),
        )
        el = handle.as_element()
        if el:
            el.click()
            print("  clicked the arrow button in the bar")
            return True
    except Exception as e:
        print(f"  could not click the arrow button: {e}")
    return False


def generate_one(page, ctx, prompt, out_base, timeout_s=180):
    prompt = " ".join(prompt.split())  # no line breaks, they could send the message early
    before = set(visible_imgs(page))

    dump_page(page, "flow_before_typing")
    box = prompt_box(page)
    try:
        box.wait_for(state="visible", timeout=15_000)
    except Exception:
        raise SystemExit(
            "Could not find a text box to type into. Saved flow_before_typing.txt and .png - "
            "paste the text file to Claude."
        )
    box.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    page.keyboard.type(prompt, delay=2)
    time.sleep(1)

    btn = page.get_by_role("button", name=GENERATE_BUTTON).last
    if btn.count():
        btn.click()
    elif not click_bar_arrow(page, box):
        page.keyboard.press("Enter")

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(3)
        close_voice_dialog(page)
        new = [s for s in visible_imgs(page) if s not in before]
        if new:
            time.sleep(3)  # let the image finish loading
            return save_image(page, ctx, new[0], out_base)
    dump_page(page, "flow_failed")
    raise SystemExit(
        "No new image appeared in Flow. Saved flow_failed.txt and flow_failed.png - "
        "paste the text file to Claude."
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="path to script.json (default: today's run)")
    ap.add_argument(
        "--scenes", action="store_true",
        help="EXPERIMENTAL: also generate scene images (needs a Flow page we have not mapped yet)",
    )
    ap.add_argument("--pause", action="store_true", help="wait for Enter after the auto setup")
    ap.add_argument("--inspect", action="store_true", help="list buttons/boxes on the page")
    args = ap.parse_args()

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
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            goto_with_retry(page, FLOW_URL)

            if args.inspect:
                input("Open a project in Flow so the prompt box is visible, then press Enter here... ")
                dump_page(page, "flow_inspect")
                return

            script_path = find_script(args.script)
            script = json.loads(script_path.read_text(encoding="utf-8"))
            # all Flow images go in "google flow images", one sub-folder per day so a new day starts fresh
            images_dir = HERE / "google flow images" / script_path.parent.name
            images_dir.mkdir(parents=True, exist_ok=True)

            characters = script.get("characters") or []
            if not characters:
                raise SystemExit("script.json has no characters. Run chatgpt_script.py again.")

            print("Setting up Flow automatically...")
            auto_setup(page)
            if args.pause:
                input(
                    'Check Chrome: the New character page with the "Describe character" bar at '
                    "the bottom should be showing (fix any step that said NOT FOUND by hand).\n"
                    "Then press Enter here and the agent will paste the character description... "
                )
            else:
                print(
                    "Pasting the character description in 15 seconds. If a step above said "
                    "NOT FOUND, do it by hand in Chrome now."
                )
                time.sleep(15)

            # one character for now: paste its description into the "Describe character" bar
            c = characters[0]
            description = f"{c.get('name', 'Character')}: {c.get('look', '')}"
            base = images_dir / "character_01"
            print(f"Character: generating from: {description}")
            saved = generate_one(page, ctx, description, base)
            print(f"Character: saved {saved.name}")
            dump_page(page, "flow_after_character")

            if args.scenes:
                print("Warning: --scenes reuses the character page's bar, which can open the voice pop-up.")
                for scene in script["scenes"]:
                    n = scene["n"]
                    base = images_dir / f"scene_{n:02d}"
                    if any(base.with_suffix(e).exists() for e in (".png", ".jpg", ".webp")):
                        print(f"Scene {n}: already done, skipping")
                        continue
                    print(f"Scene {n}: generating...")
                    saved = generate_one(page, ctx, scene["image_prompt"], base)
                    print(f"Scene {n}: saved {saved.name}")
            else:
                # capture the next Flow screens so the following steps can be built from them
                print("Next: clicking Done, then Scenes, and saving those screens...")
                ok = try_click(page, re.compile(r"^\s*done\s*$", re.I), "first", 8000)
                print(f"  Done: {'clicked' if ok else 'NOT FOUND'}")
                time.sleep(4)
                dump_page(page, "flow_after_done")
                ok = try_click(page, re.compile(r"^\s*scenes?\s*$", re.I), "first", 8000)
                print(f"  Scenes: {'clicked' if ok else 'NOT FOUND'}")
                time.sleep(4)
                dump_page(page, "flow_scenes_page")
                time.sleep(5)  # a moment to look at the Scenes page before Chrome closes
            print(f"Done. Images are in {images_dir}")
        finally:
            ctx.close()


if __name__ == "__main__":
    main()