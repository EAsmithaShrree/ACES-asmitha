"""Capture the screenshots an agent sees in one run of a review study.

    uv run python -m experiments.study_screenshots --category fitness_watch --seed 1 --review-set set1

Order: grid page, then each product page in the seeded visit order.
A product page is one screenshot if it fits. If not, it is split between
reviews, so no screenshot ever contains part of a review.
"""

import argparse
import base64
import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from selenium import webdriver
from selenium.webdriver.support.ui import WebDriverWait

from sandbox.app import app
from sandbox.study import make_layout

WIDTH, HEIGHT = 1280, 800

GRID_COLUMNS = 4  # as in .results-container in style.css

# Show items [first, end) only. `intro` is hidden on every part after the first.
SHOW_JS = """
const [items, intro, first, end] = arguments;
if (intro) document.querySelector(intro).style.display = first === 0 ? '' : 'none';
document.querySelectorAll(items).forEach(
    (el, i) => el.style.display = (i >= first && i < end) ? '' : 'none');
"""


def _page_height(driver) -> int:
    return driver.execute_script(
        "const el = document.querySelector('main, .results-container');"
        "return Math.ceil(el.getBoundingClientRect().bottom + window.scrollY)")


def _save(driver, path: Path) -> None:
    data = driver.execute_cdp_cmd("Page.captureScreenshot", {"format": "png"})["data"]
    path.write_bytes(base64.b64decode(data))


def _load(driver, url: str) -> None:
    driver.get(url)
    # Lazy images below the fold would otherwise never load.
    driver.execute_script("[...document.images].forEach(i => i.loading = 'eager')")
    WebDriverWait(driver, 10).until(lambda d: d.execute_script(
        "return document.readyState === 'complete' && [...document.images].every(i => i.naturalWidth > 0)"))


def _capture_parts(driver, stem: Path, items: str, step: int = 1, intro: str | None = None) -> list[Path]:
    """Screenshot a page, splitting only between items (or rows of `step` items)."""
    total = driver.execute_script("return document.querySelectorAll(arguments[0]).length", items)
    parts, first = [], 0
    while first < total:
        end = total
        driver.execute_script(SHOW_JS, items, intro, first, end)
        while _page_height(driver) > HEIGHT:
            end = (end - 1) // step * step  # drop the last row
            if end <= first:
                raise ValueError(f"Item {first + 1} is taller than one screenshot")
            driver.execute_script(SHOW_JS, items, intro, first, end)
        parts.append((first, end))
        first = end

    paths = []
    for number, (first, end) in enumerate(parts, 1):
        driver.execute_script(SHOW_JS, items, intro, first, end)
        suffix = f"_part{number}" if len(parts) > 1 else ""
        paths.append(stem.with_name(f"{stem.name}{suffix}.png"))
        _save(driver, paths[-1])
    return paths


def capture_run(category: str, seed: int, review_set: str, out_dir: Path) -> list[Path]:
    """Save all screenshots for one run and return them in viewing order."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.png"):
        old.unlink()
    layout = make_layout(category, seed)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)

    options = webdriver.ChromeOptions()
    options.add_argument("--headless")
    driver = webdriver.Chrome(options=options)
    try:
        # Exact screenshot size, independent of Windows display scaling.
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                               {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False})
        base = f"http://127.0.0.1:{port}/study/{category}/{review_set}/{seed}"

        _load(driver, base)
        paths = _capture_parts(driver, out_dir / "1_grid", ".product-card", step=GRID_COLUMNS)

        for position, label in enumerate(layout["visit_order"], 2):
            _load(driver, f"{base}/product/{label}")
            paths += _capture_parts(driver, out_dir / f"{position}_product_{label}", ".review", intro=".strip")
    finally:
        driver.quit()
        server.should_exit = True
        thread.join(timeout=5)

    record = {"category": category, "seed": seed, "review_set": review_set, **layout, "screenshots": [p.name for p in paths]}
    (out_dir / "layout.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", default="fitness_watch")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--review-set", default="set1")
    args = parser.parse_args()
    out = Path("experiment_logs/study_trials") / args.category / f"preview_{args.review_set}_seed{args.seed}"
    for path in capture_run(args.category, args.seed, args.review_set, out):
        print(path)
