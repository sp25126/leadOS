"""
geoapify_places.py - Geoapify Geocoding & Places API v2 Client.

Free-tier friendly (3,000 requests/day, no credit card required).
Extracts business name, address, coordinates, phone, email, website,
opening hours, and social handles from Geoapify GeoJSON responses.
"""

from typing import Optional
from utils import config_store
from utils.rate_limiter import quota
from utils.request_manager import safe_get

GEOAPIFY_GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"

GEOAPIFY_CATEGORY_MAP = {
    "cafe": "catering.cafe",
    "restaurant": "catering.restaurant,catering.fast_food",
    "bakery": "commercial.food_and_drink.bakery,catering.cafe.bakery",
    "bar": "catering.bar,catering.pub",
    "gym": "sport.fitness,sport.fitness.fitness_centre,sport.sports_centre",
    "yoga studio": "sport.fitness",
    "salon": "service.beauty,service.beauty.hairdresser",
    "spa": "service.beauty.spa,service.beauty.massage",
    "hospital": "healthcare.hospital",
    "clinic": "healthcare.clinic_or_praxis",
    "physiotherapy": "healthcare.clinic_or_praxis",
    "dental": "healthcare.dentist",
    "dentist": "healthcare.dentist",
    "pharmacy": "healthcare.pharmacy",
    "hotel": "accommodation.hotel,accommodation.guest_house,accommodation.hostel",
    "school": "education.school",
    "coaching": "education,education.school",
    "tuition": "education,education.school",
    "lawyer": "office.lawyer,office.notary",
    "ca": "office.accountant,office.tax_advisor",
    "accountant": "office.accountant,office.tax_advisor",
    "real estate": "office.estate_agent",
    "travel agency": "office.travel_agent,commercial.travel_agency",
    "coworking": "office.coworking",
    "it": "office.it,office.company",
    "software": "office.it,office.company",
    "agency": "office.advertising_agency,office.company",
    "car repair": "service.vehicle.repair,service.vehicle.car_wash",
    "auto": "service.vehicle.repair,commercial.vehicle",
    "electronics": "commercial.elektronics",
    "furniture": "commercial.houseware_and_hardware.furniture",
    "jewelry": "commercial.jewelry",
    "jewellery": "commercial.jewelry",
    "optician": "commercial.health_and_beauty.optician",
    "pet shop": "commercial.pet,pet.veterinary",
    "veterinary": "pet.veterinary",
    "florist": "commercial.florist",
    "hardware": "commercial.houseware_and_hardware.hardware_and_tools",
    "bookshop": "commercial.books",
    "supermarket": "commercial.supermarket,commercial.food_and_drink",
    "grocery": "commercial.supermarket,commercial.food_and_drink",
    "boutique": "commercial.clothing",
}

_FALLBACK_CATEGORIES = (
    "catering,commercial,service,healthcare,sport,accommodation,office,education"
)


def _get_api_key(api_key: Optional[str] = None) -> str:
    return (api_key or config_store.get("geoapify_key", "GEOAPIFY_API_KEY") or "").strip()


async def geocode_geoapify(
    location_str: str,
    api_key: Optional[str] = None,
) -> Optional[tuple[float, float]]:
    """Geocode a city/address via Geoapify Geocoding API v1."""
    key = _get_api_key(api_key)
    if not key or not location_str or not location_str.strip():
        return None
    if not quota.has_quota("geoapify"):
        return None

    data = await safe_get(
        GEOAPIFY_GEOCODE_URL,
        params={"text": location_str.strip(), "limit": 1, "apiKey": key},
        retries=2,
        base_delay=1.0,
    )
    quota.consume("geoapify")

    if isinstance(data, dict):
        features = data.get("features", [])
        if features:
            props = features[0].get("properties", {})
            lat = props.get("lat")
            lon = props.get("lon")
            if lat is not None and lon is not None:
                return float(lat), float(lon)
    return None


def _parse_geoapify_feature(feat: dict, fallback_type: str = "") -> Optional[dict]:
    """Normalize a Geoapify GeoJSON feature into a LeadOS dict."""
    props = feat.get("properties", {})
    name = (props.get("name") or "").strip()
    if not name:
        return None

    raw = props.get("datasource", {}).get("raw", {}) or {}
    contact = props.get("contact", {}) or {}

    raw_phone = (
        contact.get("phone")
        or raw.get("phone")
        or raw.get("contact:phone")
        or raw.get("mobile")
        or raw.get("contact:mobile")
        or ""
    )
    phone_str = str(raw_phone).split(";")[0].split(",")[0]
    phone = "".join(c for c in phone_str if c.isdigit() or c == "+").strip()

    website = str(
        props.get("website")
        or contact.get("website")
        or raw.get("website")
        or raw.get("contact:website")
        or raw.get("url")
        or ""
    ).strip()
    if website and not website.startswith(("http://", "https://")):
        website = "https://" + website

    email = str(
        contact.get("email")
        or raw.get("email")
        or raw.get("contact:email")
        or ""
    ).strip().lower()
    if ";" in email:
        email = email.split(";")[0].strip()

    socials = {}
    for platform, raw_key in (
        ("instagram", "contact:instagram"),
        ("facebook", "contact:facebook"),
        ("linkedin", "contact:linkedin"),
        ("twitter", "contact:twitter"),
    ):
        val = str(raw.get(raw_key) or "").strip()
        if val:
            socials[platform] = val

    cats = props.get("categories", [])
    biz_type = cats[-1].split(".")[-1] if cats else fallback_type

    return {
        "name": name,
        "address": (props.get("formatted") or props.get("address_line2") or "").strip(),
        "city": (props.get("city") or props.get("state_district") or "").strip(),
        "phone": phone,
        "website": website,
        "email": email,
        "has_website": bool(website),
        "rating": 0.0,
        "review_count": 0,
        "types": biz_type,
        "opening_hours": str(props.get("opening_hours") or raw.get("opening_hours") or ""),
        "social_media": str(socials) if socials else "",
        "lat": float(props.get("lat") or 0.0),
        "lon": float(props.get("lon") or 0.0),
        "source": "geoapify",
    }


async def search_geoapify(
    business_type: str,
    location_str: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    radius_m: int = 5000,
    api_key: Optional[str] = None,
    limit: int = 30,
) -> list[dict]:
    """Search Geoapify Places API v2 around (lat, lon). Uses 1 API credit."""
    key = _get_api_key(api_key)
    if not key:
        return []
    if not quota.has_quota("geoapify"):
        print("    [Geoapify]      Daily quota exhausted")
        return []

    if lat is None or lon is None:
        coords = await geocode_geoapify(location_str, api_key=key)
        if not coords:
            return []
        lat, lon = coords

    cat_key = business_type.strip().lower()
    categories = GEOAPIFY_CATEGORY_MAP.get(cat_key)

    params: dict = {
        "filter": f"circle:{lon},{lat},{radius_m}",
        "limit": limit,
        "apiKey": key,
    }
    if categories:
        params["categories"] = categories
    else:
        params["categories"] = _FALLBACK_CATEGORIES
        params["name"] = business_type.strip()

    data = await safe_get(GEOAPIFY_PLACES_URL, params=params, retries=2, base_delay=1.0)
    quota.consume("geoapify")

    if not isinstance(data, dict):
        return []

    leads: list[dict] = []
    for feat in data.get("features", []):
        if isinstance(feat, dict):
            parsed = _parse_geoapify_feature(feat, fallback_type=business_type)
            if parsed:
                leads.append(parsed)
    return leads
