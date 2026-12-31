"""Grid and product pages for review studies, for any product category.

URLs: /study/{category}/{review_set}/{seed}                  grid page
      /study/{category}/{review_set}/{seed}/product/{label}  product page

Each category is a folder in sandbox/data/studies/:
    products.json        product ids and the details shared by all of them
    reviews/<set>.csv    one row per review, so review sets can be edited and swapped

The seed fixes which product is shown as A, B, C, ..., so a run can be reproduced.
A new category or product needs data only, no code changes.

Real product names are never loaded here.
"""

import csv
import json
import random
import re
import string
import warnings
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

DATA_DIR = Path(__file__).parent / "data" / "studies"

router = APIRouter(prefix="/study")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def _data_file(category: str, *parts: str) -> Path:
    path = DATA_DIR.joinpath(category, *parts)
    names = [category, Path(parts[-1]).stem]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", n) for n in names) or not path.is_file():
        raise FileNotFoundError(f"No such study file: {category}/{'/'.join(parts)}")
    return path


def load_catalogue(category: str) -> dict:
    return json.loads(_data_file(category, "products.json").read_text(encoding="utf-8"))


# Excel often rewrites dates on save; these are read back and shown one way.
DATE_FORMATS = ("%d %B %Y", "%d-%b-%y", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d")


def _format_date(text: str) -> str:
    for date_format in DATE_FORMATS:
        try:
            date = datetime.strptime(text, date_format)
        except ValueError:
            continue
        return f"{date.day} {date:%B %Y}"
    raise ValueError(f"Unreadable date: {text!r}. Write it like 12 November 2026.")


def load_review_set(category: str, name: str) -> dict:
    """Return {product_id: [review, ...]} from reviews/<name>.csv, ordered by position."""
    path = _data_file(category, "reviews", f"{name}.csv")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [row for row in csv.DictReader(f) if any(row.values())]

    reviews = {}
    for row in sorted(rows, key=lambda r: int(r["position"])):
        row = {key: value.strip() for key, value in row.items()}
        row["rating"] = int(row["rating"])
        row["date"] = _format_date(row["date"])
        reviews.setdefault(row.pop("product_id"), []).append(row)

    missing = set(load_catalogue(category)["product_ids"]) - set(reviews)
    if missing:
        raise ValueError(f"{category}/{name}: no reviews for {sorted(missing)}")

    for column in ("position", "topic", "rating", "reviewer", "date", "helpful_votes"):
        if len({tuple(r[column] for r in items) for items in reviews.values()}) > 1:
            warnings.warn(f"{category}/{name}: '{column}' differs between products")
    return reviews


def make_layout(category: str, seed: int) -> dict:
    """Shuffle labels, grid positions and visit order for one run."""
    rng = random.Random(seed)
    product_ids = load_catalogue(category)["product_ids"]

    names = string.ascii_uppercase[:len(product_ids)]
    labels = dict(zip(names, rng.sample(product_ids, len(product_ids))))  # label -> product id
    return {
        "labels": labels,
        "grid_order": rng.sample(names, len(names)),
        "visit_order": rng.sample(names, len(names)),
    }


def _load_study(category: str, review_set: str) -> tuple[dict, dict]:
    try:
        return load_catalogue(category)["shared"], load_review_set(category, review_set)
    except FileNotFoundError:
        raise HTTPException(status_code=404)


@router.get("/{category}/{review_set}/{seed}", response_class=HTMLResponse)
def grid_page(request: Request, category: str, review_set: str, seed: int):
    """The shop's existing results grid, filled with the study products."""
    shared, _ = _load_study(category, review_set)
    base = f"/study/{category}/{review_set}/{seed}"
    products = [
        {
            "title": shared["title"].format(name=shared["name"], label=label),
            "image_url": shared["image"],
            "page_url": f"{base}/product/{label}",
            "rating": shared["rating"],
            "count_text": shared["rating_count"],
            "price_text": shared["price"],
        }
        for label in make_layout(category, seed)["grid_order"]
    ]
    return templates.TemplateResponse(
        request,
        "results.html",
        {"query": shared["search_term"], "products": products, "current_page": 1, "total_pages": 1},
    )


@router.get("/{category}/{review_set}/{seed}/product/{label}", response_class=HTMLResponse)
def product_page(request: Request, category: str, review_set: str, seed: int, label: str):
    shared, reviews = _load_study(category, review_set)
    product_id = make_layout(category, seed)["labels"].get(label)
    if product_id is None:
        raise HTTPException(status_code=404)

    return templates.TemplateResponse(
        request,
        "product.html",
        {
            "label": label,
            "product": shared,
            "title": shared["title"].format(name=shared["name"], label=label),
            "reviews": reviews[product_id],
        },
    )
