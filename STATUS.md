# LeadOS — Project Status Tracker

> **Last Updated:** 2026-11-26  
> **Active Focus:** Stage-wise Backend Pipeline (Stage 1 & 2 Zero-Key Open-Source Discovery/Filter/Enricher — Frontend currently paused)

---

## 1. Stage-Wise Progress Matrix

| Stage | Scope | Owner | Status | Key Files |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1** | Zero-Cost Discovery Waterfall (OSM Overpass, Geoapify 3k/day free, Photon, Nominatim, Wikidata, Directory RE) | **Me** | 🟢 **DONE** | `services/source_manager.py`, `services/overpass_scraper.py`, `services/geoapify_places.py`, `services/open_sources.py`, `services/google_maps_re.py` |
| **Stage 2** | Junk Filtering, Fuzzy Deduplication & Open-Source Website Enrichment | **Me** | 🟢 **DONE** | `services/lead_filter.py`, `services/deduplicator.py`, `services/stage1_2_enricher.py`, `utils/phone_normalizer.py` |
| **Stage 3** | Deep OSINT Contact Enrichment (DuckDuckGo HTML & Email Validation) | **Friend** | 🟡 **EXISTING / TO TUNE** | `services/duckduckgo_enricher.py`, `services/email_validator.py` |
| **Stage 4** | Free Multi-LLM Scoring & Copy (Gemini 1.5 Flash → NVIDIA NIM → OpenRouter → Rule-Based) | **Friend** | 🟡 **IN PROGRESS** | `services/llm_gateway.py` (currently Gemini + Groq; NVIDIA NIM & OpenRouter pending), `services/ai_scorer.py`, `services/personalizer.py` |
| **Stage 5** | Outreach Dispatch (Gmail SMTP + Baileys WhatsApp Bridge `:3001`) | **Friend** | 🟡 **IN PROGRESS** | `services/email_sender.py`, `services/batch_sender.py`, `services/whatsapp_client.py`, `wa-server/` (migrating to `wa-bridge/` Baileys) |
| **Automation** | Unified CLI / Cron Runner (`automation.py`) & Docker Compose | **Friend** | 🔴 **PENDING** | `lead-hunter-pro/server/automation.py` (to be created), `lead-hunter-pro/docker-compose.yml` |
| **Frontend** | Next.js 15 UI (`web/`) | **Paused** | ⏸️ **ON HOLD** | `web/` |

---

## 2. Verified Test Results

Executed inside `lead-hunter-pro/server/venv` (`Python 3.14.8`, `pytest 9.2.0`):

* `tests/test_phase1.py` (QuotaManager + PhoneNormalizer): **12 passed**
* `tests/test_phase2.py` (Overpass + SourceManager waterfall): **8 passed**
* `tests/test_stage1_2_free.py` (Overpass upgrades, Geoapify, Photon, Nominatim POI, Wikidata, Directory RE, Filter/Dedup, Stage 1+2 pipeline): **17 passed**
* **Total Verified:** **37 / 37 passed** (with mocked external HTTP calls)

---

## 3. Step-by-Step Update Log

| Date / Step | Change Summary | Files Touched |
| :--- | :--- | :--- |
| **Step 1** | Cloned `maurya` branch and audited repository architecture (`web/`, `lead-hunter-pro/server/`, `wa-server/`). | — |
| **Step 2** | Built zero-key Stage 1 discovery: expanded OSM Overpass categories (35+ niches + generic fallback + rich `contact:*` tags), added Komoot Photon, Nominatim POI, Wikidata SPARQL, and Directory RE (`google_maps_re.py`). | `overpass_scraper.py`, `open_sources.py`, `google_maps_re.py`, `source_manager.py` |
| **Step 3** | Upgraded Stage 2 filtering (50+ junk/chain patterns), deduplication (domain normalization + `rapidfuzz` + 150m Haversine proximity), and created standalone CLI/async runner `stage1_2_enricher.py`. | `lead_filter.py`, `deduplicator.py`, `stage1_2_enricher.py` |
| **Step 4** | Fixed Windows `os.makedirs("")` bug in `QuotaManager` and verified 35/35 Stage 1 & 2 unit tests passing. | `utils/rate_limiter.py`, `tests/test_stage1_2_free.py` |
| **Step 5** | Initialized `STATUS.md`, `ARCHITECTURE.md`, and `SYSTEM_DESIGN.md` as living project documentation. | `STATUS.md`, `ARCHITECTURE.md`, `SYSTEM_DESIGN.md` |
| **Step 6** | Integrated **Geoapify Places API v2 & Geocoding** (`3,000` free req/day, no card) into Stage 1 waterfall + `.env` + `QuotaManager` + `config_store`, verified live key & unit tests. | `services/geoapify_places.py`, `services/source_manager.py`, `utils/config_store.py`, `utils/rate_limiter.py`, `services/stage1_2_enricher.py`, `tests/test_stage1_2_free.py` |

---

## 4. Next Planned Milestones

1. **[Me]** Optional Stage 1 & 2 hardening: optimize `deduplicator.py` with hash-bucket indexing (`O(1)` domain/phone lookups) and run a live city validation smoke test.
2. **[Friend]** Implement NVIDIA NIM + OpenRouter fallbacks in `llm_gateway.py`.
3. **[Friend]** Stand up lightweight Baileys `wa-bridge/` on port `3001` and wire `automation.py` to consume `run_stage1_and_stage2()`.
