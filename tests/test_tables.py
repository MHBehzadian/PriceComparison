from __future__ import annotations

import json

import httpx
import pytest

from pricecomparison import tables
from pricecomparison.catalog import parse_listing
from pricecomparison.extract import ExtractError, extract_row
from pricecomparison.models import Settings, Site
from pricecomparison.scraper import HTTPFetcher

# the shape of a steel price page (ahanprice.com/Price/ورق-سیاه): a breadcrumb in
# JSON-LD, one price table per factory, then tables of specifications
BREADCRUMB = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
    {"@type": "ListItem", "position": 1, "name": "خانه", "item": "https://ahanprice.com/"},
    {"@type": "ListItem", "position": 2, "name": "ورق سیاه", "item": "https://ahanprice.com/Price/ورق-سیاه"},
]}


def price_table(factory: str, rows: list[tuple[str, str, str, str]]) -> str:
    head = "<tr><th>ضخامت</th><th>مشخصات محصول</th><th>وزن</th><th>قیمت (تومانءءء)</th><th>نوسان (تومانءءء)</th><th>تاریخ</th><th>دسترسی</th></tr>"
    body = "".join(
        f'<tr><td><span>{t}</span></td><!--[--><td><!--[-->{n}<!--]--></td><td>{w}</td><!--]-->'
        f'<td><div><span class="font-bold">{p}</span></div></td><td><span>۱٬۴۰۰</span></td><td>1405/09/18</td>'
        f'<td><button title="نمودار قیمت {n}">x</button></td></tr>'
        for t, n, w, p in rows
    )
    return (f'<div class="PagePriceTable"><a href="/Price/ورق-سیاه/کارخانه-{factory}">قیمت ورق سیاه {factory}</a>'
            f'<table class="w-full">{head}{body}</table></div>')


PAGE = (
    f'<html><head><title>قیمت ورق سیاه</title><script type="application/ld+json">{json.dumps(BREADCRUMB, ensure_ascii=False)}</script></head>'
    "<body><h1>قیمت ورق سیاه</h1>"
    + price_table("مبارکه", [
        ("2", "قیمت ورق سیاه 2 میل 2500*1250 مبارکه", "50", "۱۷۵٬۴۵۴"),
        ("2", "قیمت ورق سیاه 2 میل 1000*2000 مبارکه", "32", "۱۷۷٬۲۷۲"),
    ])
    + price_table("گیلان", [("8", "قیمت ورق سیاه 8 میل 6000*1250 گیلان", "471", "تماس بگیرید")])
    + "<h2>جدول مشخصات فنی ورق سیاه</h2><table><tr><th>مشخصات فنی</th><th>ST37</th></tr><tr><td>نوع فولاد</td><td>ساختمانی</td></tr></table>"
    + "<table><tr><th>روش خرید</th><th>مزایا</th></tr><tr><td>کارخانه</td><td>قیمت مناسب</td></tr></table>"
    + "</body></html>"
)
BASE = "https://ahanprice.com/Price/ورق-سیاه"


def test_price_table_rows_become_products():
    lst = parse_listing(PAGE, BASE)
    assert lst.method == "table"  # not the breadcrumb, not the specification tables
    assert [(i.name, i.price) for i in lst.items] == [
        ("ورق سیاه 2 میل 2500*1250 مبارکه", 175_454),
        ("ورق سیاه 2 میل 1000*2000 مبارکه", 177_272),
        ("ورق سیاه 8 میل 6000*1250 گیلان", None),  # "تماس بگیرید"
    ]
    # a weight column means the price is per kilo (marked as assumed)
    assert {(i.qty["dim"], i.qty["amount"], i.qty["assumed"]) for i in lst.items} == {("mass", 1, True)}
    page, name = tables.split_row_url(lst.items[0].url)
    assert page == BASE and name == "ورق سیاه 2 میل 2500*1250 مبارکه"


def test_breadcrumb_is_not_a_product_list():
    html = f'<script type="application/ld+json">{json.dumps(BREADCRUMB)}</script>'
    assert parse_listing(html, BASE).items == []


def test_check_reads_the_row_back():
    r = extract_row(PAGE, "ورق سیاه 2 میل 1000*2000 مبارکه")
    assert (r.price, r.method, r.qty["label"]) == (177_272, "table", "کیلوگرم")
    r = extract_row(PAGE, "قیمت ورق سیاه 8 میل 6000*1250 گیلان")  # with the "قیمت" prefix too
    assert r.available is False and r.price is None
    with pytest.raises(ExtractError, match="پیدا نشد"):
        extract_row(PAGE, "ورق سیاه 99 میل")


def test_header_unit_and_unit_column_win_over_the_weight_rule():
    head = "<tr><th>نام کالا</th><th>وزن</th><th>قیمت هر شاخه (تومان)</th></tr><tr><td>میلگرد 14 ذوب آهن</td><td>14.5</td><td>3,770,000</td></tr>"
    rows = tables.read_tables(__import__("bs4").BeautifulSoup(f"<table>{head}</table>", "html.parser"))
    assert rows[0].qty.label.startswith("شاخه")
    unit_col = "<tr><th>محصول</th><th>واحد</th><th>قیمت</th></tr><tr><td>سیمان تیپ 2</td><td>تن</td><td>3,500,000 تومان</td></tr>"
    rows = tables.read_tables(__import__("bs4").BeautifulSoup(f"<table>{unit_col}</table>", "html.parser"))
    assert (rows[0].qty.dim, rows[0].qty.amount) == ("mass", 1000)


async def test_fetcher_reads_a_page_once_for_all_its_rows():
    hits = []

    def handler(request: httpx.Request):
        hits.append(str(request.url))
        return httpx.Response(200, text=PAGE)

    s = Settings(host_delay_s=0)
    f = HTTPFetcher()
    f._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    f._client_key = (s.proxy, s.timeout_s, s.user_agent)
    site = Site(name="آهن پرایس", domains=["ahanprice.com"])
    a = await f.read(tables.row_url(BASE, "ورق سیاه 2 میل 2500*1250 مبارکه"), site, s)
    b = await f.read(tables.row_url(BASE, "ورق سیاه 2 میل 1000*2000 مبارکه"), site, s)
    await f.close()
    assert (a.price, b.price) == (175_454, 177_272)
    assert len(hits) == 1 and "#" not in hits[0]
