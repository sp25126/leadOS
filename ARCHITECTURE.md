# LeadOS — System Architecture

LeadOS is a modular, 5-stage AI lead generation and outreach automation pipeline built to discover local businesses worldwide using **zero-cost open sources first**, enrich their contact details, score them with free-tier LLMs, and dispatch personalized Email/WhatsApp outreach.

---

## 1. End-to-End Pipeline Architecture

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                            EXECUTION ENTRYPOINTS                             │
│   • Stage 1 & 2 CLI: lead-hunter-pro/server/services/stage1_2_enricher.py    │
│   • FastAPI Server : lead-hunter-pro/server/main.py (Port 8000)              │
│   • Full Cron/CLI  : lead-hunter-pro/server/automation.py (Planned)          │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                    STAGE 1: ZERO-COST DISCOVERY WATERFALL                    │
│                      (services/source_manager.py)                            │
│                                                                              │
│   Geocoding: Nominatim (1 req/s) ──► Photon (OSM) ──► Geoapify Geocode      │
│                                                                              │
│   1. OpenStreetMap Overpass (3 public mirrors, auto-radius 5km -> 20km)      │
│      └──[If < 15 results]──► 2. Geoapify Places v2 (3,000/day free)          │
│      └──[If < 15 results]──► 3. Photon OSM POI + Nominatim POI (extratags)   │
│      └──[If < 15 results]──► 4. Directory RE (services/google_maps_re.py)    │
│      └──[If < 15 results]──► 5. Wikidata SPARQL GeoSearch                    │
│      └──[Optional / free_only=False]──► 6. Google Places / Foursquare / HERE │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│             STAGE 2: FILTERING, DEDUPLICATION & WEBSITE SCRAPE               │
│          (lead_filter.py, deduplicator.py, stage1_2_enricher.py)             │
│                                                                              │
│   • Drops 50+ junk patterns (canteens, govt/religious sites, chains)         │
│   • Fuzzy deduplication (normalized domain, phone, rapidfuzz + <=150m GPS)   │
│   • Keyless website scraper: extracts emails, phones, socials, tech hints    │
│   • Outputs clean CSV & JSON to server/output/leads_{session_id}.*           │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                      STAGE 3: DEEP OSINT ENRICHMENT                          │
│              (services/duckduckgo_enricher.py, email_validator.py)           │
│                                                                              │
│   • Queries DuckDuckGo HTML for leads still missing phone/email/socials      │
│   • Scores email quality (0-3) and marks lead status (READY/PARTIAL/NEW)     │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                   STAGE 4: FREE MULTI-LLM ICP SCORING                        │
│              (services/llm_gateway.py, ai_scorer.py, personalizer.py)        │
│                                                                              │
│   • Waterfall: Gemini 1.5 Flash -> NVIDIA NIM -> OpenRouter -> Rule-Based    │
│   • Outputs: score (1-10), priority, pain_points, suggested_opening          │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                     STAGE 5: AUTONOMOUS OUTREACH DISPATCH                    │
│                                                                              │
│   • Email   : services/email_sender.py (Gmail SMTP / Brevo API fallback)     │
│   • WhatsApp: services/whatsapp_client.py -> WA Bridge Microservice (:3001)  │
│   • Batching: services/batch_sender.py (paced delays & channel limits)       │
└──────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Repository Directory Layout

```text
led os/
├── STATUS.md                          # Live stage-wise status & test log
├── ARCHITECTURE.md                    # High-level pipeline & module boundaries
├── SYSTEM_DESIGN.md                   # Data contracts, algorithms & resilience
├── README.md                          # Project overview
├── web/                               # Next.js 15 Frontend (currently paused)
└── lead-hunter-pro/
    ├── docker-compose.yml             # Multi-service orchestration
    └── server/                        # FastAPI / Python Pipeline Backend
        ├── main.py                    # FastAPI app & router registration
        ├── database.py / models.py    # Async SQLAlchemy (Supabase) + CSV fallback
        ├── routers/                   # HTTP API endpoints (leads, enrich, outreach, etc.)
        ├── services/
        │   ├── source_manager.py      # Stage 1 waterfall coordinator
        │   ├── overpass_scraper.py    # OSM Overpass query builder & parser
        │   ├── geoapify_places.py     # Geoapify Places v2 & Geocoder (3k/day free)
        │   ├── open_sources.py        # Keyless Photon, Nominatim POI, Wikidata
        │   ├── google_maps_re.py      # Keyless directory dorking & regex cards
        │   ├── lead_filter.py         # Stage 2 junk/chain pattern filter
        │   ├── deduplicator.py        # Stage 2 fuzzy & geo deduplication
        │   ├── stage1_2_enricher.py   # Standalone Stage 1+2 pipeline + CLI
        │   ├── duckduckgo_enricher.py # Stage 3 DDG OSINT scraper
        │   ├── enricher.py            # Website HTML/contact crawler & pipeline
        │   ├── llm_gateway.py         # Stage 4 multi-provider LLM router
        │   ├── ai_scorer.py           # Stage 4 ICP scoring + rule fallback
        │   ├── email_sender.py        # Stage 5 SMTP / Brevo dispatcher
        │   ├── whatsapp_client.py     # Stage 5 WA HTTP bridge client
        │   └── batch_sender.py        # Rate-paced outreach orchestrator
        ├── utils/
        │   ├── request_manager.py     # Async HTTP client with retry/backoff/UA
        │   ├── rate_limiter.py        # Thread-safe JSON-persisted quota manager
        │   ├── phone_normalizer.py    # E.164 phone normalization (+91 default)
        │   └── auth.py                # API key verification & BYOK extraction
        └── tests/                     # Pytest suite (phase 1-8 + stage1_2_free)
```

---

## 3. Team Stage Ownership

| Owner | Stages Owned | Boundary Output |
| :--- | :--- | :--- |
| **Me** | **Stage 1 + Stage 2** (`source_manager.py`, `overpass_scraper.py`, `open_sources.py`, `google_maps_re.py`, `lead_filter.py`, `deduplicator.py`, `stage1_2_enricher.py`) | Clean, filtered, deduplicated, website-scraped leads (`list[dict]` + CSV/JSON in `server/output/`). |
| **Friend** | **Stage 3 + Stage 4 + Stage 5 + `automation.py` + `wa-bridge/`** | Consumes Stage 1 & 2 leads, runs DDG OSINT, free LLM scoring/copy, and sends Email + WhatsApp outreach. |
