# RegPulse India

**Change-detection feeds on messy Indian regulatory data** (SEBI orders & circulars, RBI notifications, GST/CBIC circulars, BSE/NSE exchange filings, and state e-procurement tenders) built for **Chartered Accountants, compliance consultants, and small stock brokers**.

## What It Does
1. **Playwright Crawling (`regpulse.crawler`)** — Renders JS-injected tables and legacy ASP.NET/GePNIC portals with headless Chromium, preserves portal session cookies when fetching unstructured PDFs, and parses messy PDF/HTML text (`pypdf`).
2. **Multi-Layer Deduplication (`regpulse.pipeline.dedupe`)** — Canonicalizes URLs (strips `utm_*`, `jsessionid`, mirrors), hashes raw PDF bytes & normalized text (SHA-256), groups amendments by normalized circular/order reference numbers, and catches near-duplicates via 64-bit SimHash.
3. **Document & Compliance Field Diffing (`regpulse.pipeline.diff_engine`)** — Detects `NEW`, `AMENDED`, `CORRIGENDUM`, and `SUPERSEDED` updates, generating line-by-line unified diffs plus changed compliance fields (e.g., deadline extensions, revised penalties).
4. **LLM + Pydantic Schema Validation (`regpulse.pipeline.extractor`)** — Extracts structured compliance cards (`ExtractedNotice`) via OpenAI-compatible or Gemini APIs with strict Pydantic v2 validation and automatic validation-error retry, plus a deterministic Indian-regulatory heuristic fallback when running offline or without API keys.
5. **Multi-Channel Alert Dispatch (`regpulse.alerts`)** — Matches events against per-buyer regulator, keyword, and urgency filters, then pushes formatted alerts to **Telegram**, **WhatsApp** (Meta Cloud API / Twilio), **HMAC-SHA256 Signed Webhooks**, and **RSS/Atom** (`/api/feed.xml`).
6. **B2B SaaS Console (`regpulse.api` + `regpulse.ui`)** — Dashboard for managing ₹2,000 / ₹3,500 / ₹4,000 per month buyer tiers, browsing diffs, testing Wave 1 vs Wave 2 portal changes, and auditing alert deliveries.

## Quickstart

```powershell
# 1. Activate venv & install Chromium (one-time)
.\.venv\Scripts\Activate.ps1
playwright install chromium

# 2. Run automated tests (includes full Playwright E2E crawl + Wave 1/Wave 2 diffing)
pytest -v

# 3. Launch the web console & mock Indian portals
python -m regpulse.cli serve --port 8000
```

Open `http://127.0.0.1:8000` and click:
1. **1. Seed Buyers** (creates sample CA firm, Small Broker, and Compliance Consultant accounts)
2. **2. Crawl Wave 1 (Initial)** (crawls simulated SEBI, RBI, GST, Exchange, and State Tender portals + PDFs)
3. **3. Crawl Wave 2 (Corrigenda & Diffs)** (detects SEBI & State Tender corrigenda, new GST notification, and skips unchanged/mirror duplicates)

Or run the self-contained CLI demo:
```powershell
python -m regpulse.cli demo
```

## Configuration
Copy `.env.example` to `.env` and configure optional keys:
- `REGPULSE_OPENAI_API_KEY` or `REGPULSE_GEMINI_API_KEY` for LLM extraction (defaults cleanly to `heuristic` fallback in `auto` mode when no key is set).
- `REGPULSE_ALERT_DRY_RUN=false` + `REGPULSE_TELEGRAM_BOT_TOKEN` / WhatsApp credentials for live outbound messaging.
