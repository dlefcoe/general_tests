"""
test_ebay_finder.py - search eBay and show the cheapest listings, delivery included.

Opens a real Chrome window (using nodriver - stealthy raw CDP, no chromedriver),
runs the search, reads the price AND the delivery cost shown on each search
result card, then sorts everything by total cost (price + delivery).

Delivery costs are the ones eBay shows on the search results page for the
local postcode area. Items whose delivery cost isn't shown are counted as
free but flagged with "?".

Usage:
    python test_ebay_finder.py "wireless mouse"
    python test_ebay_finder.py "iphone 13" --pages 3 --top 15
    python test_ebay_finder.py "gaming chair" --buy-now-only

Requires: nodriver  (install with: uv pip install nodriver)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
import urllib.parse

import nodriver as uc

# JavaScript run inside the page: pull structured data out of every result card.
# eBay serves two markup variants for search results (A/B experiment), so every
# selector below matches both: li.s-item-card and li.s-card.
EXTRACT_JS = """(() => {
    const cards = document.querySelectorAll(
        'ul.srp-results > li.s-item-card, ul.srp-results > li.s-card');
    return JSON.stringify([...cards].map(li => {
        let title = null, url = null;
        const box = li.querySelector('a.su-item-card__title, .s-card__title');
        if (box) {
            const spans = [...box.querySelectorAll('span:not(.clipped)')];
            title = (spans.length ? spans : [box])
                .map(s => s.textContent).join(' ');
            const link = box.closest('a');
            url = link ? link.href : null;
        }
        const price = li.querySelector('.su-item-card__price, .s-card__price');
        const sub = li.querySelector('.su-item-card__subtitle, .s-card__subtitle');
        const time = li.querySelector('.s-card__time-left');
        const attrs = [...li.querySelectorAll(
            '.su-card-container__attributes__primary span.su-styled-text')]
            .map(s => s.textContent.trim()).filter(Boolean);
        return {
            title: title ? title.replace(/\\s+/g, ' ').trim() : null,
            url: url,
            price: price ? price.textContent.trim() : null,
            condition: sub ? sub.textContent.trim() : null,
            time_left: time ? time.textContent.trim() : null,
            attrs: attrs,
        };
    }));
})()"""


def parse_money(text: str | None) -> float | None:
    """'£1,299.99' -> 1299.99"""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    return float(m.group(0).replace(",", "")) if m else None


def currency_of(price_text: str | None, site: str) -> str:
    for sym in ("£", "$", "€"):
        if sym in (price_text or ""):
            return sym
    return "£" if site.endswith(".co.uk") else "$"


def parse_delivery(attrs: list[str]) -> tuple[float | None, str]:
    """Find the delivery cost line among a card's attributes.

    Returns (cost or None, display label). Known patterns on eBay search
    cards: "Free delivery", "+£1.00 delivery", "Free postage".
    """
    joined = " | ".join(attrs)
    m = re.search(
        r"([£$€])\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(?:delivery|postage|shipping)",
        joined,
        re.I,
    )
    if m:
        cost = float(m.group(2).replace(",", ""))
        return cost, "Free" if cost == 0 else f"+{m.group(1)}{cost:.2f}"
    if re.search(r"free\s+(?:delivery|postage|shipping)", joined, re.I):
        return 0.0, "Free"
    return None, "unknown"


def parse_item(raw: dict, site: str) -> dict | None:
    """Turn one raw card dict into an item, or None if unusable."""
    title = raw.get("title")
    url = raw.get("url")
    price = parse_money(raw.get("price"))
    if not title or not url or price is None:
        return None

    attrs = raw.get("attrs") or []
    delivery_cost, delivery_label = parse_delivery(attrs)
    counted = delivery_cost if delivery_cost is not None else 0.0

    bids = re.search(r"\b(\d+)\s*bids?\b", " | ".join(attrs), re.I)
    if bids:
        note = f"{bids.group(1)} bid" + ("s" if bids.group(1) != "1" else "")
        if raw.get("time_left"):
            note += f" · {raw['time_left']}"
    else:
        note = raw.get("condition") or ""
    if delivery_cost is None:
        note = (note + " ?").strip()

    return {
        "title": title,
        "url": url.split("#")[0].split("?")[0],
        "price": price,
        "currency": currency_of(raw.get("price"), site),
        "delivery": counted,
        "delivery_label": delivery_label,
        "total": price + counted,
        "note": note,
    }


def build_url(query: str, site: str, page: int, buy_now_only: bool) -> str:
    params = {"_nkw": query, "_sop": "15", "_pgn": str(page)}  # _sop=15: price+shipping asc
    if buy_now_only:
        params["LH_BIN"] = "1"  # note: no leading underscore (that one is ignored)
    host = "www." + site.removeprefix("www.")
    return f"https://{host}/sch/i.html?" + urllib.parse.urlencode(params)


async def fetch_page(browser, url: str) -> list[dict]:
    """Navigate to a search results page and wait for the result cards."""
    tab = await browser.get(url)
    started = time.monotonic()
    empty_after_load = 0
    while time.monotonic() - started < 30:
        await asyncio.sleep(0.5)
        title = await tab.evaluate("document.title", return_by_value=True)
        title = title if isinstance(title, str) else ""
        if re.search(r"error page|robot check|captcha", title, re.I):
            raise RuntimeError(
                "eBay showed a bot-check page. Close any VPN/proxy, wait a "
                "minute, then try again."
            )
        data = await tab.evaluate(EXTRACT_JS, return_by_value=True)
        if isinstance(data, str) and data.startswith("["):
            items = json.loads(data)
            if items:
                return items
            # page fully loaded but no result cards: no matches (or layout change)
            state = await tab.evaluate("document.readyState", return_by_value=True)
            if state == "complete":
                empty_after_load += 1
                if empty_after_load >= 3:
                    return []
            else:
                empty_after_load = 0
    return []


async def run(args) -> int:
    print(f"Searching eBay for {args.query!r} ...", file=sys.stderr)
    browser = await uc.start()
    collected: list[dict] = []
    seen: set[str] = set()
    try:
        for page in range(1, args.pages + 1):
            print(f"  scanning page {page}/{args.pages}", file=sys.stderr)
            url = build_url(args.query, args.site, page, args.buy_now_only)
            try:
                raws = await fetch_page(browser, url)
            except RuntimeError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            if not raws:
                if page == 1:
                    print(
                        "No listings found - check the search term "
                        "(or eBay may have changed its page layout).",
                        file=sys.stderr,
                    )
                    return 1
                break
            for raw in raws:
                item = parse_item(raw, args.site)
                if item and item["url"] not in seen:
                    seen.add(item["url"])
                    collected.append(item)
    finally:
        browser.stop()

    if not collected:
        print("No listings found.", file=sys.stderr)
        return 1

    collected.sort(key=lambda i: i["total"])
    shown = collected[: args.top] if args.top > 0 else collected
    print_report(args.query, collected, shown)
    return 0


def truncate(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def print_report(query: str, all_items: list[dict], shown: list[dict]) -> None:
    print()
    print(
        f"{len(all_items)} listings found for '{query}' - "
        f"cheapest {len(shown)} by total cost (price + delivery):"
    )
    print()
    header = (
        f"{'#':>3}  {'TOTAL':>9}  {'PRICE':>9}  {'DELIVERY':>9}  "
        f"{'TITLE':<44}  NOTE"
    )
    print(header)
    print("-" * len(header))
    unknown_delivery = False
    for n, it in enumerate(shown, 1):
        cur = it["currency"]
        if it["delivery_label"] == "unknown":
            unknown_delivery = True
        print(
            f"{n:>3}  {cur}{it['total']:>8.2f}  {cur}{it['price']:>8.2f}  "
            f"{it['delivery_label']:>9}  {truncate(it['title'], 44):<44}  "
            f"{truncate(it['note'], 28)}"
        )
    print()
    print("Links:")
    for n, it in enumerate(shown, 1):
        print(f"  {n:>3}. {it['url']}")
    if unknown_delivery:
        print()
        print("( ? = delivery cost not shown on the search page; counted as free )")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Search eBay and list the cheapest listings (delivery included).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='example:\n  python test_ebay_finder.py "wireless mouse" --pages 3 --top 15',
    )
    parser.add_argument("query", help='what to search for, e.g. "wireless mouse"')
    parser.add_argument(
        "--pages",
        type=int,
        default=2,
        help="search result pages to scan, ~60 items each (default: 2)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="how many cheapest to show (default: 10, 0 = all)",
    )
    parser.add_argument(
        "--buy-now-only",
        action="store_true",
        help="exclude auctions, Buy It Now listings only",
    )
    parser.add_argument(
        "--site",
        default="ebay.co.uk",
        help="eBay site to search (default: ebay.co.uk)",
    )
    args = parser.parse_args()
    if args.pages < 1:
        args.pages = 1

    # make sure £ and · survive piping/redirecting on Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    try:
        code = uc.loop().run_until_complete(run(args))
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
