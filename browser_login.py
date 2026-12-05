"""Open a persistent Chrome profile so you can log in ONCE to Google Flow, ChatGPT and Canva.

The agent reuses this same profile later, so it stays logged in.

Setup (once):
  pip install playwright
  (uses your installed Google Chrome, no extra browser download needed)

Run:
  python browser_login.py
Log in on each tab, then close the Chrome window to save the session.
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

PROFILE_DIR = Path(__file__).parent / "browser_profile"
SITES = ["https://labs.google/fx/tools/flow", "https://chatgpt.com", "https://www.canva.com"]


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            viewport=None,
            args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        first = ctx.pages[0] if ctx.pages else ctx.new_page()
        first.goto(SITES[0])
        for url in SITES[1:]:
            ctx.new_page().goto(url)
        print("Log in on each tab, then close the Chrome window to save the session.")
        ctx.wait_for_event("close", timeout=0)
    print(f"Session saved in {PROFILE_DIR}")


if __name__ == "__main__":
    main()