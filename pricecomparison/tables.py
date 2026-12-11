"""Price tables: pages that list many products as rows of a <table>
(name, weight, price, date...), as Iranian steel price sites do, instead of
one page per product.

Each row becomes its own link in the panel, addressed as the page's URL plus
"#row=<product name>"; a price check reads the page and finds that row
again by name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin

from bs4 import BeautifulSoup, Tag

from . import units
from .extract import parse_price_text, to_toman, unit_in

NAME_H = re.compile(r"مشخصات|نام|عنوان|شرح|محصول|کالا|name|product", re.I)
PRICE_H = re.compile(r"قیمت|price", re.I)
NOT_PRICE_H = re.compile(r"نوسان|تغییر|درصد|قبل|change", re.I)
WEIGHT_H = re.compile(r"وزن|weight", re.I)
UNIT_H = re.compile(r"واحد|unit", re.I)
ROW = "#row="


@dataclass
class Row:
    name: str
    price: int | None  # toman; None when the shop lists no price ("تماس بگیرید")
    qty: units.Qty | None
    href: str = ""  # a link the row itself carries, if any


def clean_name(name: str) -> str:
    """ "قیمت ورق سیاه 2 میل 2500*1250 مبارکه" -> "ورق سیاه 2 میل 2500*1250 مبارکه" """
    name = re.sub(r"\s+", " ", name or "").strip()
    return re.sub(r"^قیمت\s+", "", name)


def row_url(page: str, name: str) -> str:
    return page.split("#", 1)[0] + ROW + quote(name, safe="")


def split_row_url(url: str) -> tuple[str, str] | None:
    """(page URL, row name) for a link to a table row, else None."""
    if ROW not in url:
        return None
    page, name = url.split(ROW, 1)
    return page, unquote(name)


def _cells(tr: Tag) -> list[Tag]:
    return tr.find_all(["th", "td"], recursive=False) or tr.find_all(["th", "td"])


def _find(headers: list[str], pattern: re.Pattern, not_pattern: re.Pattern | None = None, skip: int = -1) -> int:
    for i, h in enumerate(headers):
        if i != skip and pattern.search(h) and not (not_pattern and not_pattern.search(h)):
            return i
    return -1


def read_tables(soup: BeautifulSoup, base: str = "", site_unit: str = "auto") -> list[Row]:
    """Every product row of every price table on the page. A table counts
    when its header names a product column and a price column; tables of
    specifications and the like are skipped."""
    out: list[Row] = []
    for table in soup.find_all("table"):
        trs = table.find_all("tr")
        if len(trs) < 2:
            continue
        headers = [c.get_text(" ", strip=True) for c in _cells(trs[0])]
        price_i = _find(headers, PRICE_H, NOT_PRICE_H)
        name_i = _find(headers, NAME_H, PRICE_H, skip=price_i)
        if price_i < 0 or name_i < 0:
            continue
        unit_i = _find(headers, UNIT_H)
        price_head = headers[price_i]
        # the sale unit: from the header ("قیمت هر کیلو"), a unit column, or,
        # when the table lists each item's weight, per kilogram: the weight
        # column is there because the price is per kilo
        head_qty = units.parse_per(price_head, "", units.SPEC)
        per_kilo = _find(headers, WEIGHT_H) >= 0
        for tr in trs[1:]:
            cells = _cells(tr)
            if len(cells) <= max(price_i, name_i):
                continue
            name = clean_name(cells[name_i].get_text(" ", strip=True))
            if not name:
                continue
            price_text = cells[price_i].get_text(" ", strip=True)
            v = parse_price_text(price_text)
            price = to_toman(v, unit_in(price_head + " " + price_text), site_unit) if v else None
            qty = head_qty
            if qty is None and unit_i >= 0 and unit_i < len(cells):
                qty = units.parse_per("هر " + cells[unit_i].get_text(" ", strip=True), name, units.SPEC)
            if qty is None and per_kilo:
                qty = units.Qty(units.MASS, 1, "کیلوگرم", units.DEFAULT, assumed=True)
            if qty is None:
                qty = units.parse_name(name)
            a = tr.find("a", href=True)
            out.append(Row(name, price, qty, urljoin(base, a["href"]) if a and base else ""))
    return out


def find_row(rows: list[Row], name: str) -> Row | None:
    want = units.norm(clean_name(name))
    for r in rows:
        if units.norm(r.name) == want:
            return r
    return None
