import math
import re
from urllib.parse import urlparse
from rapidfuzz import fuzz


def normalize_name(name: str) -> str:
    """Strip common suffixes and normalize."""
    name = name.lower().strip()
    # Remove punctuation
    name = re.sub(r"[^\w\s]", " ", name)
    stopwords = [
        "pvt", "ltd", "inc", "llc", "llp", "co", "the", "and",
        "cafe", "shop", "store", "centre", "center", "&",
    ]
    for w in stopwords:
        name = re.sub(rf'\b{w}\b', '', name)
    return re.sub(r'\s+', ' ', name).strip()


def _normalize_domain(url: str) -> str:
    """Normalize website URL to bare domain + path root for duplicate detection."""
    if not url:
        return ""
    u = url.strip().lower()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        parsed = urlparse(u)
        host = parsed.netloc.lstrip("www.")
        return host
    except Exception:
        return u.rstrip("/")


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance in meters between two GPS coordinates."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def is_duplicate(a: dict, b: dict, threshold: int = 85) -> bool:
    """Return True if two leads refer to the same business."""
    # 1. Website domain match (fastest check)
    da = _normalize_domain(a.get("website", "") or "")
    db = _normalize_domain(b.get("website", "") or "")
    if da and db and da == db:
        return True

    # 2. Exact phone match (strong signal)
    pa = "".join(c for c in a.get("phone", "") or "" if c.isdigit())[-10:]
    pb = "".join(c for c in b.get("phone", "") or "" if c.isdigit())[-10:]
    if pa and pb and pa == pb and len(pa) >= 10:
        return True

    # 3. Fuzzy name match (catches "Google" vs "Google Inc.")
    na = normalize_name(a.get("name", "") or "")
    nb = normalize_name(b.get("name", "") or "")
    if na and nb and fuzz.ratio(na, nb) >= threshold:
        # Check geo proximity first if both have valid coordinates
        la, loa = float(a.get("lat") or 0), float(a.get("lon") or 0)
        lb, lob = float(b.get("lat") or 0), float(b.get("lon") or 0)
        if la and loa and lb and lob:
            if _haversine_meters(la, loa, lb, lob) <= 150:
                return True

        # Confirm with city/address to avoid false positives
        city_a = (a.get("address", "") or "").lower()
        city_b = (b.get("address", "") or "").lower()
        if not city_a or not city_b:
            return True  # No location to disambiguate - assume duplicate
        addr_sim = fuzz.partial_ratio(city_a, city_b)
        return addr_sim >= 60

    return False


def deduplicate(leads: list[dict]) -> list[dict]:
    """Preserve first occurrence and merge richer data from duplicates."""
    unique: list[dict] = []
    for lead in leads:
        matched = False
        for seen in unique:
            if is_duplicate(lead, seen):
                # Merge source info
                existing_sources = seen.get("merged_sources", seen.get("source", ""))
                new_source = lead.get("source", "")
                if new_source and new_source not in existing_sources:
                    seen["merged_sources"] = (
                        f"{existing_sources}, {new_source}" if existing_sources else new_source
                    )

                # Keep better data: prefer non-empty values from any open source
                for field in [
                    "phone", "website", "email", "address", "city",
                    "opening_hours", "social_media", "types", "rating", "review_count",
                ]:
                    if not seen.get(field) and lead.get(field):
                        seen[field] = lead[field]
                        if field == "website":
                            seen["has_website"] = True

                # Prefer higher rating / review count if available from Directory RE
                if (lead.get("review_count") or 0) > (seen.get("review_count") or 0):
                    seen["review_count"] = lead["review_count"]
                if (lead.get("rating") or 0.0) > (seen.get("rating") or 0.0):
                    seen["rating"] = lead["rating"]

                matched = True
                break

        if not matched:
            lead_copy = lead.copy()
            lead_copy["merged_sources"] = lead.get("merged_sources") or lead.get("source", "")
            unique.append(lead_copy)

    return unique
