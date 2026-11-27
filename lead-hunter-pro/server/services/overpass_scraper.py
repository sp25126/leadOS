import asyncio
import re
from utils.rate_limiter import quota
from utils.request_manager import safe_post, OVERPASS_MIRRORS

CATEGORY_MAP = {
    "gym": [
        '"leisure"="fitness_centre"',
        '"amenity"="gym"',
        '"sport"="fitness"',
        '"leisure"="sports_centre"',
    ],
    "yoga studio": [
        '"leisure"="fitness_centre"["sport"="yoga"]',
        '"amenity"="gym"["sport"="yoga"]',
        '"sport"="yoga"',
    ],
    "salon": [
        '"shop"="hairdresser"',
        '"shop"="beauty"',
        '"amenity"="beauty_salon"',
    ],
    "spa": [
        '"leisure"="spa"',
        '"shop"="massage"',
        '"amenity"="spa"',
        '"shop"="beauty"',
    ],
    "cafe": [
        '"amenity"="cafe"',
        '"amenity"="coffee_shop"',
        '"shop"="coffee"',
    ],
    "bakery": [
        '"shop"="bakery"',
        '"shop"="pastry"',
        '"amenity"="bakery"',
    ],
    "restaurant": [
        '"amenity"="restaurant"',
        '"amenity"="fast_food"',
    ],
    "bar": [
        '"amenity"="bar"',
        '"amenity"="pub"',
    ],
    "hospital": [
        '"amenity"="hospital"',
        '"amenity"="clinic"',
        '"amenity"="doctors"',
    ],
    "clinic": [
        '"amenity"="clinic"',
        '"amenity"="doctors"',
        '"healthcare"="clinic"',
        '"healthcare"="doctor"',
    ],
    "physiotherapy": [
        '"healthcare"="physiotherapist"',
        '"healthcare"="rehabilitation"',
    ],
    "pharmacy": ['"amenity"="pharmacy"', '"healthcare"="pharmacy"'],
    "hotel": ['"tourism"="hotel"', '"tourism"="guest_house"', '"tourism"="hostel"'],
    "school": ['"amenity"="school"'],
    "coaching": [
        '"amenity"="coaching"',
        '"amenity"="prep_school"',
        '"amenity"="training"',
        '"office"="educational_institution"',
    ],
    "tuition": ['"amenity"="coaching"', '"amenity"="training"'],
    "dental": ['"amenity"="dentist"', '"healthcare"="dentist"'],
    "dentist": ['"amenity"="dentist"', '"healthcare"="dentist"'],
    "lawyer": ['"office"="lawyer"', '"office"="notary"'],
    "ca": ['"office"="accountant"', '"office"="tax_advisor"'],
    "accountant": ['"office"="accountant"', '"office"="tax_advisor"'],
    "real estate": ['"office"="estate_agent"', '"office"="property_management"'],
    "travel agency": ['"shop"="travel_agency"', '"office"="travel_agent"'],
    "coworking": ['"amenity"="coworking_space"', '"office"="coworking"'],
    "it": ['"office"="it"', '"office"="software"', '"office"="company"'],
    "software": ['"office"="it"', '"office"="software"'],
    "agency": ['"office"="advertising_agency"', '"office"="marketing"', '"office"="it"'],
    "car repair": ['"shop"="car_repair"', '"amenity"="car_wash"'],
    "auto": ['"shop"="car_repair"', '"shop"="car"', '"shop"="motorcycle_repair"'],
    "electronics": ['"shop"="electronics"', '"shop"="mobile_phone"', '"shop"="computer"'],
    "furniture": ['"shop"="furniture"', '"shop"="interior_decoration"'],
    "jewelry": ['"shop"="jewelry"'],
    "jewellery": ['"shop"="jewelry"'],
    "optician": ['"shop"="optician"'],
    "pet shop": ['"shop"="pet"', '"amenity"="veterinary"'],
    "veterinary": ['"amenity"="veterinary"'],
    "photography": ['"craft"="photographer"', '"shop"="photo"'],
    "printing": ['"shop"="copyshop"', '"craft"="printer"'],
    "florist": ['"shop"="florist"'],
    "hardware": ['"shop"="hardware"', '"shop"="doityourself"'],
    "bookshop": ['"shop"="books"'],
    "supermarket": ['"shop"="supermarket"', '"shop"="convenience"'],
    "grocery": ['"shop"="supermarket"', '"shop"="greengrocer"', '"shop"="convenience"'],
    "boutique": ['"shop"="clothes"', '"shop"="boutique"', '"shop"="fashion"'],
    "plumber": ['"craft"="plumber"'],
    "electrician": ['"craft"="electrician"'],
}

MIRROR_KEYS = ["overpass_main", "overpass_kumi", "overpass_private"]


def build_overpass_query(category: str, lat: float, lon: float, radius_m: int = 5000) -> str:
    """Build an Overpass QL query supporting mapped categories and generic OSM fallbacks."""
    cat_clean = category.strip().lower()
    tags = CATEGORY_MAP.get(cat_clean)

    union_parts = []
    if tags:
        for tag in tags:
            union_parts.append(f'  node(around:{radius_m},{lat},{lon})[{tag}];')
            union_parts.append(f'  way(around:{radius_m},{lat},{lon})[{tag}];')
    else:
        # Try exact tag values across common OSM keys + case-insensitive name match
        safe_cat = re.sub(r'["\\]', "", cat_clean)
        fallback_tags = [
            f'"amenity"="{safe_cat}"',
            f'"shop"="{safe_cat}"',
            f'"office"="{safe_cat}"',
            f'"leisure"="{safe_cat}"',
            f'"craft"="{safe_cat}"',
            f'"tourism"="{safe_cat}"',
            f'"name"~"{safe_cat}",i',
        ]
        for tag in fallback_tags:
            union_parts.append(f'  node(around:{radius_m},{lat},{lon})[{tag}];')
            union_parts.append(f'  way(around:{radius_m},{lat},{lon})[{tag}];')

    union_body = "\n".join(union_parts)
    return f"[out:json][timeout:25];\n(\n{union_body}\n);\nout body center;"


def _extract_osm_socials(tags: dict) -> dict:
    """Extract social handles/URLs directly from OSM contact:* tags."""
    social = {}
    social_tag_map = {
        "instagram": ["contact:instagram", "instagram"],
        "facebook": ["contact:facebook", "facebook"],
        "twitter": ["contact:twitter", "twitter"],
        "linkedin": ["contact:linkedin", "linkedin"],
        "youtube": ["contact:youtube", "youtube"],
        "whatsapp": ["contact:whatsapp", "whatsapp"],
    }
    for platform, keys in social_tag_map.items():
        for k in keys:
            val = (tags.get(k) or "").strip()
            if val:
                social[platform] = val
                break
    return social


def _parse_element(el: dict) -> dict | None:
    """Parse an Overpass node/way element into a normalized LeadOS dict."""
    tags = el.get("tags", {})
    name = (tags.get("name") or tags.get("brand") or "").strip()
    if not name:
        return None

    lat = el.get("lat") or el.get("center", {}).get("lat", 0)
    lon = el.get("lon") or el.get("center", {}).get("lon", 0)

    raw_phone = (
        tags.get("phone")
        or tags.get("contact:phone")
        or tags.get("mobile")
        or tags.get("contact:mobile")
        or tags.get("contact:whatsapp")
        or ""
    )
    # Take first number if multiple separated by ; or ,
    if ";" in raw_phone:
        raw_phone = raw_phone.split(";")[0]
    elif "," in raw_phone:
        raw_phone = raw_phone.split(",")[0]
    phone = "".join(c for c in raw_phone if c.isdigit() or c == "+").strip()

    website = (
        tags.get("website")
        or tags.get("contact:website")
        or tags.get("url")
        or ""
    ).strip()
    if website and not website.startswith(("http://", "https://")):
        website = "https://" + website

    email = (tags.get("email") or tags.get("contact:email") or "").strip().lower()
    if ";" in email:
        email = email.split(";")[0].strip()

    address = tags.get("addr:full", "").strip()
    if not address:
        address = ", ".join(
            filter(
                None,
                [
                    tags.get("addr:housenumber", ""),
                    tags.get("addr:street", ""),
                    tags.get("addr:suburb", ""),
                    tags.get("addr:city", "") or tags.get("addr:town", ""),
                    tags.get("addr:state", ""),
                    tags.get("addr:postcode", ""),
                ],
            )
        )

    city = (
        tags.get("addr:city")
        or tags.get("addr:town")
        or tags.get("addr:suburb")
        or ""
    ).strip()

    socials = _extract_osm_socials(tags)

    biz_type = (
        tags.get("amenity")
        or tags.get("shop")
        or tags.get("leisure")
        or tags.get("office")
        or tags.get("craft")
        or tags.get("healthcare")
        or tags.get("tourism")
        or ""
    )

    return {
        "name": name,
        "address": address,
        "city": city,
        "phone": phone,
        "website": website,
        "email": email,
        "has_website": bool(website),
        "rating": 0.0,
        "review_count": 0,
        "types": biz_type,
        "opening_hours": tags.get("opening_hours", ""),
        "social_media": str(socials) if socials else "",
        "lat": float(lat) if lat else 0.0,
        "lon": float(lon) if lon else 0.0,
        "osm_id": f"{el.get('type', 'node')}/{el.get('id', '')}" if el.get("id") else "",
        "source": "osm",
    }


async def search_overpass(
    category: str, lat: float, lon: float, radius_m: int = 5000
) -> list[dict]:
    """
    Search Overpass API for leads across 3 public mirrors.
    Auto-expands radius if results are sparse (less than 5).
    """
    current_radius = radius_m
    max_radius = 20000  # Max 20km

    for attempt in range(2):  # Try initial, then expand if needed
        query = build_overpass_query(category, lat, lon, current_radius)
        payload = {"data": query}

        for i, url in enumerate(OVERPASS_MIRRORS):
            key = MIRROR_KEYS[i]
            if not quota.has_quota(key):
                print(f"    [{key}] [WARN] Quota exhausted, trying next mirror")
                continue

            result = await safe_post(url, data=payload)
            quota.consume(key)

            if result and isinstance(result, dict) and "elements" in result:
                elements = result.get("elements", [])
                leads = [_parse_element(el) for el in elements if isinstance(el, dict)]
                leads = [l for l in leads if l is not None]

                if len(leads) >= 5 or current_radius >= max_radius or attempt > 0:
                    if attempt > 0:
                        print(f"    [OSM] Expanded search found {len(leads)} leads.")
                    return leads

                print(f"    [OSM] Sparse results ({len(leads)}). Expanding radius...")
                break
            else:
                print(f"    [{key}] [ERROR] No response or bad format")

        current_radius = min(current_radius * 2, max_radius)
        await asyncio.sleep(1)

    return []
