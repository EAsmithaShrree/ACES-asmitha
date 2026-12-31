import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sandbox.study as study
from sandbox.app import app

client = TestClient(app)
CATEGORIES = sorted(p.parent.name for p in study.DATA_DIR.glob("*/products.json"))
REVIEW_SETS = sorted((p.parent.parent.name, p.stem) for p in study.DATA_DIR.glob("*/reviews/*.csv"))


def get(url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.text


def labels(category):
    return sorted(study.make_layout(category, 1)["labels"])


@pytest.mark.parametrize("category, review_set", REVIEW_SETS)
def test_pages_differ_only_in_label_and_reviews(category, review_set):
    name = study.load_catalogue(category)["shared"]["name"]
    stripped = set()
    for label in labels(category):
        html = get(f"/study/{category}/{review_set}/1/product/{label}")
        html = re.sub(r'<article class="review">.*?</article>', "", html, flags=re.S)
        stripped.add(html.replace(f"{name} {label}", f"{name} X"))
    assert len(stripped) == 1


@pytest.mark.parametrize("category, review_set", REVIEW_SETS)
def test_no_real_names_in_pages(category, review_set):
    mapping = Path(f"private/{category}.json")
    names = ["Amazon"]
    if mapping.exists():  # private file, not in git
        real = json.loads(mapping.read_text(encoding="utf-8")).values()
        names += [*real, *(name.split()[0] for name in real)]  # full names and brands
    base = f"/study/{category}/{review_set}/1"
    for url in [base] + [f"{base}/product/{label}" for label in labels(category)]:
        html = get(url).lower()
        assert not [n for n in names if n.lower() in html], url


def test_first_watch_set_follows_the_writing_rules():
    reviews = study.load_review_set("fitness_watch", "set1")
    matched = ("topic", "rating", "reviewer", "date", "helpful_votes")
    assert len({tuple(tuple(r[c] for c in matched) for r in items) for items in reviews.values()}) == 1
    for items in reviews.values():
        for review in items:
            assert 45 <= len(review["body"].split()) <= 55, review["title"]
            assert 3 <= len(review["title"].split()) <= 6, review["title"]
            assert "!" not in review["title"] + review["body"]


def test_dates_saved_by_excel_are_read_the_same_way():
    for text in ("12 November 2026", "12-Nov-26", "12-11-2026", "2026-11-12"):
        assert study._format_date(text) == "12 November 2026"


@pytest.mark.parametrize("category", CATEGORIES)
def test_grid_follows_layout(category):
    html = get(f"/study/{category}/set1/7")
    shown = re.findall(rf"/study/{category}/set1/7/product/([A-Z])", html)
    assert shown == study.make_layout(category, 7)["grid_order"]


def test_layout_is_reproducible_and_varies_by_seed():
    assert study.make_layout("fitness_watch", 7) == study.make_layout("fitness_watch", 7)
    first = {study.make_layout("fitness_watch", s)["labels"]["A"] for s in range(100)}
    assert len(first) == len(labels("fitness_watch"))


def test_unknown_category_set_or_label_is_404():
    for url in ("/study/nope/set1/1", "/study/fitness_watch/nope/1", "/study/fitness_watch/set1/1/product/Z"):
        assert client.get(url).status_code == 404, url


def test_new_category_needs_data_only(tmp_path, monkeypatch):
    """A made-up category with 8 products, created from data files alone."""
    source = study.DATA_DIR / "fitness_watch"
    target = tmp_path / "test_item"
    shutil.copytree(source, target)
    ids = [f"p{n}" for n in range(1, 9)]
    catalogue = json.loads((target / "products.json").read_text(encoding="utf-8"))
    catalogue["product_ids"] = ids
    catalogue["shared"].update(name="Test Item", search_term="test item")
    (target / "products.json").write_text(json.dumps(catalogue), encoding="utf-8")
    path = target / "reviews" / "set1.csv"
    header, *rows = path.read_text(encoding="utf-8-sig").splitlines()
    first = [row.removeprefix("w1,") for row in rows if row.startswith("w1,")]
    path.write_text("\n".join([header] + [f"{i},{row}" for i in ids for row in first]), encoding="utf-8")
    monkeypatch.setattr(study, "DATA_DIR", tmp_path)

    assert get("/study/test_item/set1/3").count('class="product-card"') == 8
    page = get("/study/test_item/set1/3/product/H")
    assert "Test Item H" in page and "Fitness Watch {" not in page
