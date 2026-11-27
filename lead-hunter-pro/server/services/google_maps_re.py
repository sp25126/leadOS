"""
google_maps_re.py - Zero-Cost Directory Dorking & Regex Card Extraction.

Fallback Stage-1 discovery source when OSM Overpass returns < MIN_RESULTS.
Uses respectful public web requests with rotating browser headers to extract
business cards (name, rating, review count, phone, website, basic location)
from open web directory snippets without requiring any paid API keys.
"""

import re
from typing import Optional
from urllib.parse import urlparse
from bs4 import BeautifulSoup

from utils.request_manager import safe_get

DDG_HTML_URL = "https://html.duckduckgo.com/html/"

# Regex extractors for business card snippets
_RATING_RE = re.compile(
    r'(?:rated\s*|rating[:\s]*)?([1-5](?:\.\d)?)\s*(?:/\s*5|stars?|★|⭐)',
    re.IGNORECASE,
)
_REVIEWS_RE = re.compile(
    r'(\d[\d,]*)\+?\s*(?:reviews?|ratings?|votes?)',
    re.IGNORECASE,
)
_PHONE_RE = re.compile(
    r'(?:\+91[\s\-]?|0)?[6-9]\d{4}[\s\-]?\d{5}|\+\d{1,3}[\s\-]?\d{6,12}'
)

_DIRECTORY_SUFFIX_RE = re.compile(
    r'\s*[-|•·]\s*(?:justdial|sulekha|indiamart|zomato|swiggy|tripadvisor|'
    r'yelp|google\s*maps|facebook|instagram|linkedin|practo|magicpin|jd|'
    r'near\s+me|reviews|photos|contact\s+number|address).*$',
    re.IGNORECASE,
)

_LISTICLE_PREFIX_RE = re.compile(
    r'^(?:top\s*\d+|best\s*\d*|\d+\s+best|list\s+of|find\s+best)\b',
    re.IGNORECASE,
)

_AGGREGATOR_DOMAINS = {
    "justdial.com", "sulekha.com", "indiamart.com", "yelp.com",
    "tripadvisor.com", "tripadvisor.in", "zomato.com", "swiggy.com",
    "facebook.com", "instagram.com", "linkedin.com", "youtube.com",
    "magicpin.in", "practo.com", "wikipedia.org", "duckduckgo.com",
    "google.com", "maps.google.com",
}


def _clean_title(title: str) -> str:
    """Clean search result title to isolate the business name."""
    cleaned = _DIRECTORY_SUFFIX_RE.sub("", title).strip(" -|•·:")
    return cleaned.strip()


def _is_aggregator_url(url: str) -> bool:
    """Return True if URL belongs to a directory/social aggregator rather than the business site."""
    if not url:
        return True
    try:
        host = urlparse(url).netloc.lower().lstrip("www.")
        return any(host == d or host.endswith("." + d) for d in _AGGREGATOR_DOMAINS)
    except Exception:
        return True


def parse_directory_card(
    title: str,
    snippet: str,
    url: str = "",
    location_str: str = "",
    business_type: str = "",
) -> Optional[dict]:
    """Extract a structured LeadOS dict from a single directory search card."""
    name = _clean_title(title)
    if not name or len(name) < 3:
        return None
    if _LISTICLE_PREFIX_RE.search(name):
        return None

    combined = f"{title} {snippet}"

    rating = 0.0
    m_rating = _RATING_RE.search(combined)
    if m_rating:
        try:
            val = float(m_rating.group(1))
            if 1.0 <= val <= 5.0:
                rating = val
        except ValueError:
            pass

    review_count = 0
    m_rev = _REVIEWS_RE.search(combined)
    if m_rev:
        try:
            review_count = int(m_rev.group(1).replace(",", ""))
        except ValueError:
            pass

    phone = ""
    m_phone = _PHONE_RE.search(combined)
    if m_phone:
        phone = "".join(c for c in m_phone.group(0) if c.isdigit() or c == "+")

    website = url if (url and url.startswith("http") and not _is_aggregator_url(url)) else ""

    return {
        "name": name,
        "address": location_str,
        "city": location_str,
        "phone": phone,
        "website": website,
        "email": "",
        "has_website": bool(website),
        "rating": rating,
        "review_count": review_count,
        "types": business_type,
        "opening_hours": "",
        "lat": 0.0,
        "lon": 0.0,
        "source": "directory_re",
    }


def parse_ddg_directory_html(
    html: str,
    location_str: str = "",
    business_type: str = "",
) -> list[dict]:
    """Parse DuckDuckGo HTML search page into structured business cards."""
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    leads: list[dict] = []

    for result in soup.select(".result"):
        a_tag = result.select_one(".result__a")
        snip_tag = result.select_one(".result__snippet")
        if not a_tag:
            continue

        title = a_tag.get_text(" ", strip=True)
        href = a_tag.get("href", "")
        snippet = snip_tag.get_text(" ", strip=True) if snip_tag else ""

        card = parse_directory_card(
            title=title,
            snippet=snippet,
            url=href,
            location_str=location_str,
            business_type=business_type,
        )
        if card:
            leads.append(card)

    return leads


async def search_directory_re(
    business_type: str,
    location_str: str,
    radius_m: int = 5000,
    max_queries: int = 2,
) -> list[dict]:
    """
    Perform zero-key directory dorking & regex card extraction via DuckDuckGo HTML.
    Respects rate limits and stops immediately if blocked/challenged.
    """
    if not business_type or not location_str:
        return []

    queries = [
        f'"{business_type}" "{location_str}" rating reviews contact',
        f'{business_type} in {location_str} phone address',
    ][:max_queries]

    all_cards: list[dict] = []
    for q in queries:
        html = await safe_get(
            DDG_HTML_URL,
            params={"q": q},
            retries=1,
            base_delay=1.5,
            is_scrape=True,
        )
        if not html or not isinstance(html, str):
            continue
        # Stop immediately if an anti-bot/challenge page is served
        lower_html = html.lower()
        if "captcha" in lower_html or "anomaly-modal" in lower_html:
            print("    [DirectoryRE]  Challenge detected — aborting cleanly")
            break

        cards = parse_ddg_directory_html(
            html,
            location_str=location_str,
            business_type=business_type,
        )
        all_cards.extend(cards)

    return all_cards
