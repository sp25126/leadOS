import re

# ============================================================
# JUNK BUSINESS NAMES - drop before enrichment (50+ patterns)
# ============================================================
_JUNK_NAME_PATTERNS = [
    # Institutional / government / campus catering
    r'\bcanteen\b', r'hostel\s*mess\b', r'\bmess\s*hall\b',
    r'police\s*station', r'railway\s*station', r'metro\s*station',
    r'bus\s*(?:stand|stop|depot)', r'\bjudicial\b', r'army\s*canteen',
    r'\bncc\b', r'municipal\b', r'government\b', r'\bgovt\.?\b',
    r'university\s*canteen', r'college\s*canteen', r'school\s*canteen',
    r'hospital\s*canteen', r'lab\s*canteen', r'\bcoep\b',
    r'microbiology', r'students?\s*mess', r'staff\s*canteen',
    r'panchayat\b', r'collectorate\b', r'tehsil\b', r'post\s*office',
    # Religious / public infrastructure
    r'\btemple\b', r'\bmandir\b', r'\bmasjid\b', r'\bmosque\b',
    r'\bchurch\b', r'\bgurudwara\b', r'\bderasar\b', r'\bashram\b',
    r'\batm\b', r'\bparking\b', r'petrol\s*pump', r'gas\s*station',
    r'fuel\s*station', r'charging\s*station', r'toll\s*plaza',
    r'public\s*toilet', r'sulabh\b', r'water\s*tank', r'substation',
    # Generic / unnamed / directory listicle artifacts
    r'^canteen$', r'^mess$', r'^restaurant$', r'^cafe$',
    r'^food$', r'^snacks?$', r'^gym$', r'^salon$', r'^clinic$',
    r'^hospital$', r'^hotel$', r'^shop$', r'^store$',
    r'^(?:top|best)\s*\d+\b', r'\bnear\s+me\b',
]

_JUNK_REGEX = re.compile('|'.join(_JUNK_NAME_PATTERNS), re.IGNORECASE)

# ============================================================
# CHAIN / FRANCHISE NAMES - drop before enrichment
# ============================================================
_CHAIN_NAMES = [
    "mcdonald", "mcdonalds", "mcdonald's", "burger king", "kfc",
    "taco bell", "subway", "dominos", "domino's",
    "pizza hut", "starbucks", "barista",
    "cafe coffee day", "ccd", "costa coffee", "tim hortons",
    "dunkin", "baskin robbins", "natural ice cream",
    "amul", "havmor", "bata", "reliance",
    "big bazaar", "dmart", "d-mart", "walmart", "decathlon",
    "hungry jacks", "red rooster",
    "wow momo", "haldiram", "bikanervala",
    "gold's gym", "golds gym", "anytime fitness", "cult.fit", "cult fit",
    "talwalkars", "lakme salon", "jawed habib", "vlcc", "kaya skin",
    "apollo pharmacy", "medplus", "wellness forever", "lenskart",
    "oyo ", "treebo", "fabhotel", "taj hotel", "marriott", "hyatt",
]

# ============================================================
# GARBAGE OSM NAMES - single words, no meaning
# ============================================================
_GARBAGE_NAME_REGEX = re.compile(
    r'^(purohit|nishat|paramount|unknown|'
    r'n/?a|test|sample|new business|shop|store|outlet|point|place|'
    r'corner|centre|center|house|home|room|stall|counter|unnamed|untitled)$',
    re.IGNORECASE,
)

# Name too short to be a real business
_MIN_NAME_LENGTH = 3


def is_junk_lead(lead: dict) -> tuple[bool, str]:
    """
    Returns (should_drop: bool, reason: str).
    Call this BEFORE any enrichment.
    """
    name = (lead.get("name") or "").strip()

    # Empty or too short
    if len(name) < _MIN_NAME_LENGTH:
        return True, "name_too_short"

    # Purely numeric or coordinate-like
    if re.match(r'^[\d\s\.,\-/]+$', name):
        return True, "name_is_numeric"

    # Junk institutional name
    if _JUNK_REGEX.search(name):
        return True, "junk_pattern"

    # Chain / franchise
    name_lower = name.lower()
    for chain in _CHAIN_NAMES:
        if chain in name_lower:
            return True, f"chain_brand: {chain}"

    # Garbage single-word OSM entry
    if _GARBAGE_NAME_REGEX.match(name):
        return True, "garbage_osm_name"

    return False, ""


def filter_leads(leads: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Returns (valid_leads, dropped_leads).
    Each dropped lead has a 'drop_reason' key added.
    """
    valid, dropped = [], []
    for lead in leads:
        should_drop, reason = is_junk_lead(lead)
        if should_drop:
            dropped.append({**lead, "drop_reason": reason})
        else:
            valid.append(lead)

    if dropped:
        print(
            f"[FILTER] Dropped {len(dropped)}/{len(leads)}: "
            f"{[d.get('name', '?') for d in dropped[:10]]}"
        )
    return valid, dropped
