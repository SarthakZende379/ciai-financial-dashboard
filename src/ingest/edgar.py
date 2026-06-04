"""EDGAR data access: CIK resolution, companyfacts fetch, submission history.
All responses are cached to disk so we never re-hit the network for the same data."""

import json
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

_DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
CACHE_DIR = _DATA_DIR / "cache"

SEC_BASE = "https://data.sec.gov"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"

# SEC requires a descriptive User-Agent or returns 403.
USER_AGENT = "Sarthak Zende sarthakzende379@gmail.com"
HEADERS = {"User-Agent": USER_AGENT}

_REQUEST_DELAY = 0.15  # ~6-7 req/s — well under SEC's 10 req/s cap


def _fetch_json(url: str, cache_path: Path) -> dict:
    """Fetch a JSON URL, returning the cached copy if it already exists."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    time.sleep(_REQUEST_DELAY)
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    cache_path.write_text(json.dumps(data), encoding="utf-8")
    return data


def resolve_cik(ticker: str) -> str:
    """Return the zero-padded 10-digit CIK for a ticker symbol.

    Resolves from the SEC's authoritative company_tickers.json — never trust a
    CIK from memory, as a wrong CIK silently pulls the wrong company's data.
    """
    cache = CACHE_DIR / "company_tickers.json"
    tickers = _fetch_json(SEC_TICKERS_URL, cache)
    ticker_upper = ticker.upper()
    for entry in tickers.values():
        if entry["ticker"] == ticker_upper:
            return str(entry["cik_str"]).zfill(10)
    raise ValueError(f"Ticker '{ticker_upper}' not found in SEC company_tickers.json")


def fetch_company_facts(cik: str) -> dict:
    """Fetch and cache the full XBRL company-facts JSON for a zero-padded CIK.

    The returned dict has shape:
      {cik, entityName, facts: {us-gaap: {Concept: {label, description,
        units: {USD: [{start, end, val, accn, fy, fp, form, filed, frame?}]}}}}}

    Values (val) are raw USD — never thousands or millions.
    """
    url = f"{SEC_BASE}/api/xbrl/companyfacts/CIK{cik}.json"
    cache = CACHE_DIR / f"companyfacts_{cik}.json"
    return _fetch_json(url, cache)


def fetch_submissions(cik: str) -> dict:
    """Fetch and cache the submission history for a CIK.

    Contains recent and historical filing metadata including accession numbers,
    form types, and filing dates. Used to locate narrative filings (Phase 4).
    """
    url = f"{SEC_BASE}/submissions/CIK{cik}.json"
    cache = CACHE_DIR / f"submissions_{cik}.json"
    return _fetch_json(url, cache)


def get_filing_index(cik: str, accession: str) -> dict:
    """Fetch the filing index page for a specific accession number."""
    nodash = accession.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{nodash}/{nodash}-index.json"
    cache = CACHE_DIR / f"index_{accession}.json"
    return _fetch_json(url, cache)


def list_recent_filings(cik: str, form_type: str, n: int = 4) -> list[dict]:
    """Return the n most recent filings of form_type (e.g. '10-K', '10-Q').

    Each entry has keys: accessionNumber, filingDate, form, primaryDocument.
    """
    submissions = fetch_submissions(cik)
    recent = submissions.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    dates = recent.get("filingDate", [])
    docs = recent.get("primaryDocument", [])

    results = []
    for form, accn, date, doc in zip(forms, accessions, dates, docs):
        if form == form_type:
            results.append(
                {"accessionNumber": accn, "filingDate": date, "form": form, "primaryDocument": doc}
            )
            if len(results) == n:
                break
    return results
