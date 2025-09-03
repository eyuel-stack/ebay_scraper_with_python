"""Simple Playwright scraper for eBay

Usage:
  python main.py --query "laptop" --output laptops.csv --max 50

This script collects up to `--max` listings from eBay search results and
writes them to a CSV.
"""

from __future__ import annotations

import argparse
import csv
import random
import time
from typing import Dict, List
from urllib.parse import quote_plus

from playwright.sync_api import sync_playwright


STEALTH_JS = r"""
// Basic navigator/property shims to reduce detection
Object.defineProperty(navigator, 'webdriver', {get: () => false});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
window.chrome = window.chrome || { runtime: {} };
// Provide a reasonable userAgent data for headless
window.__nightmare = true;
"""


def random_user_agent() -> str:
    uas = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Safari/605.1.15",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    ]
    return random.choice(uas)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Playwright eBay scraper (basic)")
    p.add_argument("--query", required=True, help="Search keyword, e.g. 'laptop'")
    p.add_argument("--output", default="output.csv", help="Output CSV file path")
    p.add_argument(
        "--max", type=int, default=50, help="Maximum number of items to collect"
    )
    p.add_argument(
        "--headless",
        action="store_true",
        help="Run browser headless (default is headed)",
    )
    p.add_argument(
        "--slow", type=int, default=0, help="slow_mo ms for the browser (0=off)"
    )
    return p.parse_args()


def extract_item(el) -> Dict[str, str] | None:
    try:
        title_el = el.query_selector(".s-item__title")
        link_el = el.query_selector("a.s-item__link")
        price_el = el.query_selector(".s-item__price")
        shipping_el = el.query_selector(".s-item__shipping") or el.query_selector(
            ".s-item__logisticsCost"
        )
        condition_el = el.query_selector(".s-item__subtitle")

        if not title_el or not link_el:
            return None

        title = title_el.inner_text().strip()
        href = link_el.get_attribute("href") or ""
        price = price_el.inner_text().strip() if price_el else ""
        shipping = shipping_el.inner_text().strip() if shipping_el else ""
        condition = condition_el.inner_text().strip() if condition_el else ""

        return {
            "title": title,
            "price": price,
            "shipping": shipping,
            "condition": condition,
            "url": href,
        }
    except Exception:
        return None


def scrape(
    query: str, max_items: int, output: str, headless: bool, slow_mo: int
) -> None:
    collected: List[Dict[str, str]] = []
    ua = random_user_agent()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless, slow_mo=slow_mo or None, args=["--no-sandbox"]
        )
        context = browser.new_context(
            user_agent=ua, viewport={"width": 1280, "height": 800}
        )
        context.add_init_script(STEALTH_JS)

        page = context.new_page()

        page.set_default_navigation_timeout(60000)
        page.set_default_timeout(30000)

        try:
            page.route(
                "**/*",
                lambda route, request: (
                    route.abort()
                    if request.resource_type in ("image", "font")
                    else route.continue_()
                ),
            )
        except Exception:
            pass

        page_count = 1
        while len(collected) < max_items:
            search_url = f"https://www.ebay.com/sch/i.html?_nkw={quote_plus(query)}&_pgn={page_count}"
            print(f"Navigating to page {page_count}: {search_url}")
            try:
                page.goto(search_url, timeout=60000, wait_until="domcontentloaded")
            except Exception as e:
                print("Navigation failed:", e)
                break

            try:
                page.wait_for_selector(
                    "a.s-item__link, a[href*='/itm/']", timeout=15000
                )

                if (
                    page.query_selector("iframe[src*='recaptcha']")
                    or page.query_selector("input[name='captcha']")
                    or page.query_selector("div.g-recaptcha")
                    or page.query_selector("text=are you human")
                ):
                    print(
                        "Blocked by CAPTCHA or bot check on eBay. Try headed mode, slower pacing, or a proxy."
                    )
                    break
            except Exception:
                print("No listings found on this page.")
                break

            anchors = page.query_selector_all("a.s-item__link, a[href*='/itm/']")
            print(f"Found {len(anchors)} candidate anchors on page {page_count}")

            for a in anchors:
                if len(collected) >= max_items:
                    break

                time.sleep(random.uniform(0.2, 0.8))

                href = a.get_attribute("href") or ""
                if not href:
                    continue

                try:
                    info = a.evaluate(
                        r"""(a) => {
						const title = (a.innerText || '').trim();
						const li = a.closest('li');
						// Try several selectors for price/shipping/condition
						const priceEl = li && (li.querySelector('.s-item__price') || li.querySelector('[aria-label*="price"]') || li.querySelector('.s-item__detail .s-item__price'));
						const shippingEl = li && (li.querySelector('.s-item__shipping') || li.querySelector('.s-item__logisticsCost'));
						const condEl = li && (li.querySelector('.s-item__subtitle') || li.querySelector('.SECONDARY_INFO'));
						return {
							title: title || '',
							price: priceEl ? priceEl.innerText.trim() : '',
							shipping: shippingEl ? shippingEl.innerText.trim() : '',
							condition: condEl ? condEl.innerText.trim() : ''
						};
					}"""
                    )
                except Exception:
                    continue

                data = {
                    "title": (
                        info.get("title", "")
                        if isinstance(info, dict)
                        else info["title"]
                    ),
                    "price": (
                        info.get("price", "")
                        if isinstance(info, dict)
                        else info["price"]
                    ),
                    "shipping": (
                        info.get("shipping", "")
                        if isinstance(info, dict)
                        else info["shipping"]
                    ),
                    "condition": (
                        info.get("condition", "")
                        if isinstance(info, dict)
                        else info["condition"]
                    ),
                    "url": href,
                }

                # skip duplicate
                if any(d["url"] == data["url"] for d in collected):
                    continue

                # skip empty titles
                if not data["title"]:
                    continue

                collected.append(data)

            # move_to_next page
            if len(collected) < max_items:
                page_count += 1
                time.sleep(random.uniform(1.0, 2.5))
            else:
                break

        browser.close()

    # CSV
    if collected:
        keys = ["title", "price", "shipping", "condition", "url"]
        with open(output, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            for row in collected:
                writer.writerow(row)

        print(f"Saved {len(collected)} items to {output}")
    else:
        print("No items collected.")


def main() -> None:
    args = parse_args()
    scrape(args.query, args.max, args.output, args.headless, args.slow)


if __name__ == "__main__":
    main()
