"""Offline tests for ozon/api.py: the product record with its pop-ups.

    python -m pytest ozon/test_api.py -q

fetch is replaced by the saved pages of ozon/fixtures/ (2026-12-03): socks whose
picker hides 9 colours behind a "+9" tile and opens a size-fit pop-up.
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cache import DontCache  # noqa: E402
from ozon import api, fetch, parsers  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def page(name):
    with gzip.open(os.path.join(FX, name), "rt", encoding="utf-8") as f:
        return parsers.load_page(f.read())


SOCKS = page("product_universal_aspects_1574782712.json.gz")
SOCKS_PAGE2 = page("product_1574782712_page2.json.gz")
ALL_VARIANTS = page("modal_all_variants_1574782712.json.gz")
SIZE_FIT = page("modal_size_fit_3071370872.json.gz")


@pytest.fixture
def site(monkeypatch):
    asked = []

    def fetch_page(path, what=None, product=False):
        asked.append(path.split("?")[0])
        if path.startswith(parsers.ALL_VARIANTS_MODAL):
            return ALL_VARIANTS
        if path.startswith(parsers.SIZE_FIT_MODAL):
            return SIZE_FIT
        raise AssertionError(path)

    monkeypatch.setattr(fetch, "fetch_product", lambda sku: (SOCKS, SOCKS_PAGE2))
    monkeypatch.setattr(fetch, "fetch_page", fetch_page)
    return asked


def test_details_read_every_variant_and_the_size_fit(site):
    record = api._product_details(1574782712)
    assert not isinstance(record, DontCache)
    assert site == [parsers.ALL_VARIANTS_MODAL, parsers.SIZE_FIT_MODAL]
    colours, sizes = record["variants"]
    assert len(colours["options"]) == 20 and len(sizes["options"]) == 2
    assert record["model_info"] == "Размер на модели 48, Рост 170 см"
    assert record["size_fit"]["verdict"] == "Соответствует" and record["size_fit"]["true_to_size_percent"] == 78


def test_a_failed_popup_keeps_the_page_and_is_not_cached(site, monkeypatch):
    def failing(path, what=None, product=False):
        raise fetch.OzonUpstreamError("timeout")

    monkeypatch.setattr(fetch, "fetch_page", failing)
    record = api._product_details(1574782712)
    assert isinstance(record, DontCache)
    colours = record.data["variants"][0]
    assert len(colours["options"]) == 11 and colours["options_count"] == 20      # the page's own 11 of 20
    assert record.data["size_fit"] is None


def test_a_product_without_popups_costs_no_more_calls(site, monkeypatch):
    iphone = page("product_5792593898.json.gz")
    monkeypatch.setattr(fetch, "fetch_product", lambda sku: (iphone, page("product_5792593898_page2.json.gz")))
    record = api._product_details(5792593898)
    assert site == [] and not isinstance(record, DontCache)
    assert record["size_fit"] is None
