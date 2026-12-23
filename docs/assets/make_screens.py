"""Take the README's screenshots from the demo, in the light and the dark theme.

Start the demo first (made-up data only), then run this:

    uv run budgy --demo --port 8799 &
    uv run --with playwright --with pillow python docs/assets/make_screens.py [name ...]

It needs a Chromium for Playwright (`uv run --with playwright playwright install chromium`),
or any Chrome / Chromium named in CHROME.
"""

import io
import os
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "screens"
URL = "http://localhost:8799/"
HIDE = "#demo-badge, .note.banner { display: none !important; } * { caret-color: transparent; }"

# name: (address, what to click on the way, the card to crop to (None: the whole window))
SHOTS = {
    "home": ("#home", [], None),
    "analyse": ("#spend", ["Analyse"], None),
    "wealth": ("#wealth", ["Overview"], None),
    "plan": ("#plan", [], None),
    "platforms": ("#wealth", ["Platforms"], None),
    "review": ("#spend", ["Review"], "section.card >> nth=1"),
    "statement": ("#spend", ["Review", "Bank statement"], "section.card >> nth=0"),
}


def shoot(page, url, clicks, crop):
    page.goto(URL + url)
    page.wait_for_timeout(1500)
    page.add_style_tag(content=HIDE)
    for label in clicks:
        page.get_by_text(label, exact=True).first.click()
        page.wait_for_timeout(1200)
    page.mouse.move(5, 895)
    page.wait_for_timeout(2000)
    clip = None
    if crop:
        box = page.locator(crop).first.bounding_box()
        clip = {"x": box["x"] - 28, "y": box["y"] - 16, "width": box["width"] + 56, "height": min(box["height"], 640) + 44}
    return page.screenshot(clip=clip, full_page=bool(crop))


def main(only):
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        for scheme in ("light", "dark"):
            page = browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
            for name, (url, clicks, crop) in SHOTS.items():
                if only and name not in only:
                    continue
                png = shoot(page, url, clicks, crop)
                Image.open(io.BytesIO(png)).save(OUT / f"{name}-{scheme}.webp", quality=90, method=6)
                print(f"docs/assets/screens/{name}-{scheme}.webp")
            page.close()
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
