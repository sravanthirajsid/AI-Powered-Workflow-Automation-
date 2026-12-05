"""Step 3: turn each saved scene image into a short video clip with Canva AI.

What it does (the same steps you described):
  1. opens the Canva AI video generator page (goes straight there instead of searching Google,
     because Google shows robot checks to automated browsers)
  2. clicks "Generate video"
  3. clicks the "+" (Add something to your request) and uploads the scene image from
     "google flow images"
  4. types the scene's video prompt from script.json and generates the clip
  5. downloads the clip into "canva videos/<date>/scene_01.mp4"

Run:
  python canva_videos.py                 # scene 1 only (a safe first test)
  python canva_videos.py --count 5       # first 5 scenes
  python canva_videos.py --with-dialogue # also add the dialogue line to the prompt

Log in to Canva once first: run browser_login.py, log in to Canva, close the window.
Close other Chrome windows that use browser_profile before running.
"""
import argparse
import base64
import json
import re
import shutil
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from flow_images import (
    HERE,
    PROFILE_DIR,
    PROMPT_BOX,
    click_bar_arrow,
    dump_page,
    find_script,
    goto_with_retry,
    try_click,
)

CANVA_URL = "https://www.canva.com/features/ai-video-generator/"
VIDEOS_DIR = HERE / "videos download"  # finished videos are saved here
PLUS_RE = re.compile(r"add something to your request", re.I)
UPLOAD_RE = re.compile(r"upload|from (your )?(device|computer)|this device|my device", re.I)
# only boxes you can actually see (the page also has hidden, read-only text areas)
VISIBLE_BOX = (
    'textarea:visible:not([readonly]), div[contenteditable="true"]:visible, [role="textbox"]:visible, '
    'input[type="text"]:visible, input:not([type]):visible'
)


def video_srcs(page):
    return page.evaluate(
        "() => [...document.querySelectorAll('video')].map(v => v.currentSrc || v.src).filter(Boolean)"
    )


def find_plus(page):
    """The '+' button next to 'Add something to your request'."""
    for loc in (
        page.get_by_role("button", name=PLUS_RE),
        page.get_by_label(PLUS_RE),
        page.locator('[aria-label*="Add something" i], [title*="Add something" i]'),
        page.get_by_text(PLUS_RE),
    ):
        if loc.count():
            return loc.first
    return None


def _files(image):
    """One image path or a list of paths -> a list of strings (several files can be uploaded at once)."""
    items = image if isinstance(image, (list, tuple)) else [image]
    return [str(i) for i in items]


def click_bar_button(page, box, first=True):
    """Click the first (or last) button in the bar that holds the text box."""
    try:
        handle = page.evaluate_handle(
            """([el, first]) => {
                let n = el;
                for (let i = 0; i < 8 && n; i++) {
                    n = n.parentElement;
                    if (!n) break;
                    const b = [...n.querySelectorAll('button, [role=button]')].filter(x => x.offsetParent !== null);
                    if (b.length >= 2) return first ? b[0] : b[b.length - 1];
                }
                return null;
            }""",
            [box.element_handle(), first],
        )
        el = handle.as_element()
        if el:
            el.click()
            return True
    except Exception as e:
        print(f"  could not click a button in the bar: {e}")
    return False


def try_set_input(page, image):
    """Many upload buttons have a hidden file input; give the image straight to it."""
    inp = page.locator('input[type="file"]')
    if inp.count():
        try:
            inp.last.set_input_files(_files(image))
            return True
        except Exception:
            return False
    return False


def count_imgs(page):
    try:
        return page.locator("img:visible").count()
    except Exception:
        return 0


def thumbs_appeared(page, before, need=1, timeout_s=None):
    """True if the uploaded images' thumbnails showed up (waits for all `need` of them)."""
    timeout_s = timeout_s or (25 + 3 * need)
    end = time.time() + timeout_s
    best = 0
    while time.time() < end:
        got = count_imgs(page) - before
        best = max(best, got)
        if got >= need:
            return True
        time.sleep(1)
    if best > 0:
        print(f"  only {best} of {need} thumbnails appeared")
        return True
    return False


MENU_JS = """() => [...document.querySelectorAll(
  'button, [role=button], [role=menuitem], [role=option], [role=listitem], a, li, [tabindex]')]
  .filter(e => e.offsetParent !== null)
  .map(e => ((e.innerText || e.getAttribute('aria-label') || '').trim().split('\\n')[0]).slice(0, 50))
  .filter(t => t)"""


def visible_labels(page):
    try:
        return set(page.evaluate(MENU_JS))
    except Exception:
        return set()


DROP_JS = """async ([el, files, how]) => {
  const dt = new DataTransfer();
  for (const f of files) {
    const bytes = Uint8Array.from(atob(f.b64), c => c.charCodeAt(0));
    dt.items.add(new File([bytes], f.name, {type: f.mime}));
  }
  el.focus();
  if (how === 'paste') {
    el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
  } else {
    for (const type of ['dragenter', 'dragover', 'drop']) {
      el.dispatchEvent(new DragEvent(type, {dataTransfer: dt, bubbles: true, cancelable: true}));
    }
  }
}"""


def send_files_by_event(page, box, image, how):
    """Hand the files to the page like a mouse drag-and-drop, or like Ctrl+V, without any menu."""
    try:
        payload = []
        for f in map(Path, _files(image)):
            ext = f.suffix.lower()
            mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/webp" if ext == ".webp" else "image/png"
            payload.append({"name": f.name, "mime": mime, "b64": base64.b64encode(f.read_bytes()).decode()})
        page.evaluate(DROP_JS, [box.element_handle(), payload, how])
        return True
    except Exception as e:
        print(f"  could not {how} the files: {e}")
        return False


def attach_image(page, image, box):
    """Upload the image(s) through the '+' button and check they really arrived. True if attached."""
    files = _files(image)
    before = count_imgs(page)

    openers = []
    plus = find_plus(page)
    if plus is not None:
        openers.append(("the + (Add something to your request)", lambda: plus.click()))
    openers.append(("the first button in the prompt bar", lambda: click_bar_button(page, box, True)))

    for label, opener in openers:
        print(f"  trying {label}...")
        labels_before = visible_labels(page)
        sent = False
        try:
            with page.expect_file_chooser(timeout=4000) as fc:
                opener()
            fc.value.set_files(files)
            sent = True
        except Exception:
            pass  # no file window opened: probably a menu opened

        if not sent:
            time.sleep(1.5)
            new = sorted(visible_labels(page) - labels_before)
            print(f"  the click opened something new, with: {new[:15]}")
            dump_page(page, "canva_plus_menu")
            # try the new items, the upload-looking ones first; the one that opens a file window wins
            for item in sorted(new, key=lambda t: 0 if UPLOAD_RE.search(t) else 1)[:6]:
                try:
                    with page.expect_file_chooser(timeout=3000) as fc:
                        page.get_by_text(item, exact=True).first.click()
                    fc.value.set_files(files)
                    sent = True
                    print(f"  the item '{item}' opened the file window")
                    break
                except Exception:
                    page.keyboard.press("Escape")  # close whatever opened, then open the menu again
                    time.sleep(1)
                    try:
                        opener()
                    except Exception:
                        pass
                    time.sleep(1.5)
            if not sent:
                page.keyboard.press("Escape")
                time.sleep(1)

        if sent:
            if thumbs_appeared(page, before, need=len(files)):
                return True
            print("  the files were given to Canva but no thumbnails appeared, trying another way...")

    # next: drop the files onto the prompt bar (like dragging them in), then try pasting them
    for how in ("drop", "paste"):
        print(f"  trying to {how} the files onto the prompt bar...")
        if send_files_by_event(page, box, image, how) and thumbs_appeared(page, before, need=len(files)):
            return True

    # last resort: a hidden file input on the page
    if try_set_input(page, image) and thumbs_appeared(page, before, need=len(files)):
        return True
    return False


def save_video(page, ctx, src, path):
    """Download the video from its address; falls back to fetching it inside the page."""
    if src.startswith("http"):
        try:
            resp = ctx.request.get(src)
            if resp.ok and len(resp.body()) > 10_000:
                path.write_bytes(resp.body())
                return True
        except Exception:
            pass
    try:
        b64 = page.evaluate(
            """async (src) => {
                const r = await fetch(src);
                const b = new Uint8Array(await r.arrayBuffer());
                let s = '';
                for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768));
                return btoa(s);
            }""",
            src,
        )
        data = base64.b64decode(b64)
        if len(data) > 10_000:
            path.write_bytes(data)
            return True
    except Exception as e:
        print(f"  could not download the video: {e}")
    return False


def scroll_and_click(page, pattern, max_scrolls=14):
    """Scroll down the page a bit at a time until `pattern` shows up, then click it."""
    page.mouse.move(640, 400)
    for _ in range(max_scrolls):
        if try_click(page, pattern, "first", 800):
            return True
        page.mouse.wheel(0, 700)
        time.sleep(1.2)
    return False


def open_generator(ctx, page):
    goto_with_retry(page, CANVA_URL)
    time.sleep(4)
    dump_page(page, "canva_step1_landing")
    known = len(ctx.pages)
    # the "AI generated videos" part is further down the page, so scroll until the button appears
    ok = scroll_and_click(page, re.compile(r"generate\s+(an?\s+)?(ai\s+)?video|create a video clip", re.I))
    if not ok:
        page.evaluate("window.scrollTo(0, 0)")
        time.sleep(1)
        ok = scroll_and_click(page, re.compile(r"ai[- ]generated videos?", re.I))
        print("  (clicked the 'AI generated videos' part instead)" if ok else "")
    print(f"  Generate video: {'clicked' if ok else 'NOT FOUND (do this one by hand)'}")
    time.sleep(6)
    if len(ctx.pages) > known:  # Canva opened a new tab
        page = ctx.pages[-1]
        page.bring_to_front()
        print("  (Canva opened a new tab, using it)")
    dump_page(page, "canva_step2_generator")
    return page


QUESTION_RE = re.compile(r"what kind of video would you like", re.I)
STORY_RE = re.compile(r"stor(y[- ]?driven|ytelling)\s+video", re.I)  # "Storytelling video" or "Story-driven video"
SKIP_RE = re.compile(r"^\s*skip\s*$", re.I)
NEXT_BOX_RE = re.compile(r"what task should we complete next", re.I)
_answers = {"n": 0}  # how many questions were answered in this generation (stops endless clicking)


def answer_canva_questions(page):
    """Canva AI may ask 'What kind of video would you like to generate?'. Pick the story option."""
    try:
        if _answers["n"] >= 3:
            return False
        # once the normal 'What task should we complete next?' box is there, the question is answered
        if page.get_by_placeholder(NEXT_BOX_RE).count() or page.get_by_text(NEXT_BOX_RE).count():
            return False
        q = page.get_by_text(QUESTION_RE).first
        if q.count() and q.is_visible():
            if try_click(page, STORY_RE, "first", 2000):
                print("  Canva asked what kind of video: chose the story option")
            elif try_click(page, SKIP_RE, "first", 2000):
                print("  Canva asked what kind of video: clicked Skip")
            else:
                return False
            _answers["n"] += 1
            time.sleep(3)
            dump_page(page, "canva_after_question")
            return True
    except Exception:
        pass
    return False


def wait_for_prompt_box(page, timeout_s=90):
    """Answer Canva AI's questions (if any) until a normal text box is on screen."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if answer_canva_questions(page):
            time.sleep(4)
            continue
        box = page.locator(VISIBLE_BOX).last
        if box.count():
            try:
                box.wait_for(state="visible", timeout=2000)
                return box
            except Exception:
                pass
        time.sleep(2)
    return None


READY_RE = re.compile(r"video is ready|added your video|created video", re.I)


def ready_count(page):
    """How many 'video is ready / Created video' messages Canva AI has shown so far."""
    try:
        return page.get_by_text(READY_RE).count()
    except Exception:
        return 0


def box_text_len(box):
    try:
        return box.evaluate("el => (el.value || el.innerText || '').trim().length")
    except Exception:
        return 0


def press_send(page, box, tries=12):
    """Press send until the text box is empty. Canva ignores send while images are still uploading."""
    for i in range(tries):
        if i % 2 == 0:
            if not click_bar_arrow(page, box):
                page.keyboard.press("Enter")
        else:
            page.keyboard.press("Enter")
        time.sleep(4)
        if box_text_len(box) < 5:
            return True
        print("  ...the message is still in the box (Canva may still be uploading), trying again")
    print("  WARNING: the message could not be sent")
    return False


def send_prompt(page, box, text):
    """Type the text ONCE, then send it."""
    box.click()
    page.keyboard.type(text, delay=3)
    time.sleep(1)
    return press_send(page, box)


def continue_in_thread(page, image, prompt, timeout_s=420):
    """Scene 2, 3, ...: stay in the same Canva AI chat and add the next clip to the same video."""
    _answers["n"] = 0
    prompt = " ".join(prompt.split())
    before = ready_count(page)
    box = wait_for_prompt_box(page, 40)
    if box is None:
        dump_page(page, "canva_failed")
        raise SystemExit("Could not find the 'What task should we complete next?' box. Saved canva_failed.*")

    if attach_image(page, image, box):
        print(f"  attached {image.name}")
    else:
        print("  could not attach the image automatically. Click + and upload it by hand now (20 s)...")
        time.sleep(20)
    time.sleep(3)

    box = page.locator(VISIBLE_BOX).last
    text = (
        "Add this image as the next scene of the same video, right after the previous clip. "
        "Keep the same characters and style. " + prompt
    )
    send_prompt(page, box, text)
    print("  prompt sent, waiting for Canva to add the clip...")

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(5)
        answer_canva_questions(page)
        if ready_count(page) > before:
            time.sleep(3)
            dump_page(page, "canva_after_next_scene")
            return True
    dump_page(page, "canva_failed")
    raise SystemExit("Canva did not finish the next scene. Saved canva_failed.* - send me the screenshot.")


SAVED = []   # every file saved from a download in this run
_AUTO = {}   # which Chrome windows already save their downloads automatically
DOWNLOAD_RE = re.compile(r"^\s*download\s*$", re.I)


def ensure_auto_save(ctx, prefix):
    """Save EVERY download from this Chrome window into 'videos download', also ones you click by hand.

    This window is controlled by the script, so Chrome does not show a normal Downloads list here,
    and any file it downloads is thrown away when the window closes - unless the script saves it.
    """
    if id(ctx) in _AUTO:
        _AUTO[id(ctx)]["prefix"] = prefix
        return
    holder = {"prefix": prefix}
    _AUTO[id(ctx)] = holder
    VIDEOS_DIR.mkdir(exist_ok=True)

    def on_download(d):
        try:
            target = VIDEOS_DIR / f"{holder['prefix']}_{d.suggested_filename}"
            d.save_as(str(target))
            SAVED.append(target)
            print(f"  download saved: {target}")
        except Exception as e:
            print(f"  could not save the download: {e}")

    def hook(pg):
        pg.on("download", on_download)

    for pg in ctx.pages:
        hook(pg)
    ctx.on("page", hook)


def find_download_button(page, timeout_s):
    """Wait until a visible Download button is on the page (Canva shows it after the video is made)."""
    end = time.time() + timeout_s
    while time.time() < end:
        for loc in (
            page.get_by_role("button", name=re.compile(r"download", re.I)),
            page.get_by_text(DOWNLOAD_RE),
        ):
            try:
                if loc.count() and loc.first.is_visible():
                    return loc.first
            except Exception:
                pass
        time.sleep(2)
    return None


def download_design(page, prefix, final_copy=None, card_text=None, timeout_s=420):
    """Click Download -> (pop-up) Download and save the finished video in 'videos download'."""
    ensure_auto_save(page.context, prefix)
    baseline = len(SAVED)
    time.sleep(5)  # give Canva a moment to show the finished video

    btn = find_download_button(page, 40)
    if btn is None and card_text:
        print("  Download button not visible yet, opening the finished video first...")
        try_click(page, re.compile(re.escape(card_text[:30]), re.I), "first", 5000)
        time.sleep(4)
        btn = find_download_button(page, 40)

    if btn is None:
        dump_page(page, "canva_download_failed")
        print("  Download button NOT FOUND. Click Download -> MP4 -> Download in Canva yourself; "
              "the agent saves the file.")
    else:
        btn.click()
        time.sleep(4)
        dump_page(page, "canva_download_dialog")
        if len(SAVED) == baseline:
            # a pop-up opened (MP4, quality, Download): press the Download button inside it
            pressed = False
            try:
                inner = page.get_by_role("dialog").get_by_role("button", name=DOWNLOAD_RE).last
                inner.wait_for(state="visible", timeout=6000)
                inner.click()
                pressed = True
            except Exception:
                pass
            if not pressed:
                try_click(page, DOWNLOAD_RE, "last", 8000)
        print("  Canva is preparing the file, this can take a minute...")

    start = time.time()
    told = False
    while time.time() - start < timeout_s and len(SAVED) == baseline:
        time.sleep(3)
        if not told and time.time() - start > 60:
            told = True
            dump_page(page, "canva_download_failed")
            print("  No download yet. Click Download -> MP4 -> Download in Canva yourself now; "
                  "the agent saves it.")
    if len(SAVED) == baseline:
        print("  No download started.")
        return None
    saved = SAVED[-1]
    if final_copy:
        shutil.copy(saved, final_copy)
    return saved

def make_long_video(page, ctx, images, prompt, timeout_s=1200):
    """Upload ALL the images at once and ask Canva AI for one long video from them."""
    _answers["n"] = 0
    prompt = " ".join(prompt.split())
    ready_before = ready_count(page)
    box = wait_for_prompt_box(page)
    if box is None:
        dump_page(page, "canva_failed")
        raise SystemExit("Could not find a text box on the Canva page. Saved canva_failed.*")

    if attach_image(page, images, box):
        print(f"  attached {len(images)} images")
    else:
        print("  could not attach the images automatically. Click + and upload them all by hand (60 s)...")
        time.sleep(60)
    time.sleep(5 + 1.5 * len(images))  # let every upload finish
    dump_page(page, "canva_images_attached")

    box = page.locator(VISIBLE_BOX).last
    send_prompt(page, box, prompt)
    print("  prompt sent, waiting for Canva to build the video (can take several minutes)...")

    deadline = time.time() + timeout_s
    minutes = 0
    retries = 0
    seen_asks = 0
    ask_upload = re.compile(r"upload or select|please upload|please attach|attach the (five |\d+ )?images", re.I)
    while time.time() < deadline:
        time.sleep(5)
        answer_canva_questions(page)
        if ready_count(page) > ready_before:
            time.sleep(3)
            dump_page(page, "canva_long_video_ready")
            return True

        asks = page.get_by_text(ask_upload).count()
        if retries < 4 and asks > seen_asks:  # Canva asked for images (again)
            retries += 1
            seen_asks = asks
            box = page.locator(VISIBLE_BOX).last
            if box_text_len(box) > 20:
                print("  the follow-up message is already typed, sending it...")
                press_send(page, box)
                time.sleep(10)
                continue

            # which image does Canva say is missing? ("Please upload scene_02.png.")
            wanted, names = images, []
            try:
                txt = page.get_by_text(re.compile(r"please upload", re.I)).last.inner_text()
                sentence = txt[txt.lower().find("please upload"):].split(". ")[0]
                names = re.findall(r"scene_\d+\.(?:png|jpe?g|webp)", sentence)
                wanted = [im for im in images if im.name in names] or images
            except Exception:
                pass
            if names and wanted is not images:
                print(f"  Canva says it is missing: {', '.join(names)} - uploading just that one...")
                message = f"Here is {', '.join(names)}. Now please create the video with all {len(images)} images in order."
            else:
                print("  Canva asks for the images, attaching them now and answering...")
                message = "Here are all the images, in order from scene_01 to the last one. Please create the video now."

            if attach_image(page, wanted, box):
                time.sleep(4 + 1.5 * len(wanted))  # let the upload finish before sending
                box = page.locator(VISIBLE_BOX).last
                send_prompt(page, box, message)
            else:
                print("  could not attach them automatically - click + and upload them by hand (60 s)...")
                time.sleep(60)
            time.sleep(10)
        if int(time.time() - (deadline - timeout_s)) // 60 > minutes:
            minutes += 1
            print(f"  still waiting ({minutes} min)...")
    dump_page(page, "canva_failed")
    raise SystemExit("Canva did not finish the video. Saved canva_failed.* - send me the screenshot.")


def generate_clip(page, ctx, image, prompt, out_path, timeout_s=360):
    _answers["n"] = 0
    prompt = " ".join(prompt.split())  # no line breaks, they could send the message early
    before = set(video_srcs(page))
    ready_before = ready_count(page)

    box = wait_for_prompt_box(page)
    if box is None:
        dump_page(page, "canva_failed")
        raise SystemExit(
            "Could not find a visible text box on the Canva page. Saved canva_failed.txt and .png - "
            "paste the text file to Claude and tell me what the Canva window shows."
        )

    if attach_image(page, image, box):
        print(f"  attached {image.name}")
    else:
        print("  could not attach the image automatically. Click + and upload it by hand now (20 s)...")
        time.sleep(20)
    time.sleep(4)
    dump_page(page, "canva_step3_image_attached")

    box = page.locator(VISIBLE_BOX).last  # find it again, the page may have redrawn
    box.click()
    page.keyboard.type(prompt, delay=3)
    time.sleep(1)
    if not click_bar_arrow(page, box):
        page.keyboard.press("Enter")
    print("  prompt sent, waiting for the video (Canva can take a few minutes)...")

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(5)
        answer_canva_questions(page)
        new = [s for s in video_srcs(page) if s not in before]
        if new:
            time.sleep(3)
            if save_video(page, ctx, new[0], out_path):
                return out_path
            break
        if ready_count(page) > ready_before:
            time.sleep(3)
            print("  Canva says the video is ready (it will be in the final download).")
            return None
    dump_page(page, "canva_failed")
    raise SystemExit(
        "No finished video was saved. Saved canva_failed.txt and .png - paste the text file and "
        "tell me what the Canva window showed."
    )


def image_for_scene(images_dir, n):
    for stem in (f"scene_{n:02d}", "character_01"):
        for ext in (".png", ".jpg", ".webp"):
            f = images_dir / f"{stem}{ext}"
            if f.exists():
                return f
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", help="path to script.json (default: today's / newest run)")
    ap.add_argument("--count", type=int, default=1, help="how many scenes to turn into video")
    ap.add_argument("--with-dialogue", action="store_true", help="add the dialogue to the prompt")
    args = ap.parse_args()

    script_path = find_script(args.script)
    script = json.loads(script_path.read_text(encoding="utf-8"))
    day = script_path.parent.name
    images_dir = HERE / "google flow images" / day
    out_dir = HERE / "canva videos" / day
    out_dir.mkdir(parents=True, exist_ok=True)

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
            ensure_auto_save(ctx, day)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            print("Opening Canva AI...")
            page = open_generator(ctx, page)
            print("Starting in 15 seconds. If a step above said NOT FOUND, do it by hand in Chrome now.")
            time.sleep(15)

            thread_started = False
            made_any = False
            for scene in script["scenes"][: args.count]:
                n = scene["n"]
                out = out_dir / f"scene_{n:02d}.mp4"
                if out.exists():
                    print(f"Scene {n}: already done, skipping")
                    continue
                image = image_for_scene(images_dir, n)
                if image is None:
                    print(f"Scene {n}: no image in {images_dir}, skipping")
                    continue
                prompt = scene["video_prompt"]
                if args.with_dialogue and scene.get("dialogue"):
                    prompt += f" Dialogue: {scene['dialogue']}"
                if not thread_started:
                    print(f"Scene {n}: generating from {image.name}...")
                    saved = generate_clip(page, ctx, image, prompt, out)
                    thread_started = True
                    print(f"Scene {n}: done" + (f", saved {out.name}" if saved else ""))
                else:
                    print(f"Scene {n}: adding to the same video from {image.name}...")
                    continue_in_thread(page, image, prompt)
                    print(f"Scene {n}: added")
                made_any = True

            if made_any:
                print("Downloading the finished video from Canva...")
                download_design(page, day, out_dir / "final.mp4")
            print(f"Done. Videos are in {out_dir}")
        finally:
            ctx.close()


if __name__ == "__main__":
    main()