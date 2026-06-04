"""Download SEC filing HTML, extract MD&A and Risk Factors text, chunk into NarrativeChunks.

Strategy:
- Primary: parse the inline XBRL HTML document (the .htm primary document).
  These are structured with SEC iXBRL, which means the narrative text is in
  <div> / <p> tags that follow section headers like "Item 7" or "Item 1A".
- Section detection: scan for headings matching known Item numbers, then
  collect all text until the next major Item heading.
- Chunking: split on ~800-token boundaries with 100-token overlap (by word
  count proxy: 800 words ≈ 1000 tokens). Smaller chunks = better retrieval
  precision; larger = more context per chunk. 800 words is a reasonable balance
  for SEC prose.
- All responses cached to data/filings/ so we never re-download.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import warnings

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from src.ingest.edgar import HEADERS, _REQUEST_DELAY
from src.models import NarrativeChunk

_DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
_FILINGS_DIR = _DATA_DIR / "filings"
_SEC_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"

# Sections we want to extract, keyed by the canonical label and the regex
# patterns that match the section header in 10-K and 10-Q filings.
SECTIONS = {
    "MD&A": [
        r"item\s*7[^a]",                              # Item 7 (not 7A)
        r"management.{0,30}discussion.{0,30}analysis",
    ],
    "Risk Factors": [
        r"item\s*1a",
        r"risk\s+factors",
    ],
    "Business": [
        r"item\s*1[^a0-9]",
        r"^business$",
    ],
}

# Regexes that mark the END of a section (start of the next major item)
_NEXT_ITEM = re.compile(
    r"^\s*item\s+\d+[a-z]?\b",
    re.IGNORECASE | re.MULTILINE,
)

_CHUNK_WORDS = 800   # target words per chunk
_OVERLAP_WORDS = 100  # overlap between adjacent chunks


def _fetch_filing_html(cik: str, accession: str, primary_doc: str) -> str:
    """Download and cache the primary HTML document for a filing."""
    nodash = accession.replace("-", "")
    url = f"{_SEC_ARCHIVE}/{int(cik)}/{nodash}/{primary_doc}"
    cache = _FILINGS_DIR / f"{accession}_{primary_doc}"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists():
        return cache.read_text(encoding="utf-8", errors="replace")
    time.sleep(_REQUEST_DELAY)
    resp = requests.get(url, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    text = resp.text
    cache.write_text(text, encoding="utf-8", errors="replace")
    return text


def _clean_text(raw: str) -> str:
    """Strip HTML tags and collapse whitespace."""
    soup = BeautifulSoup(raw, "lxml")
    # Remove script, style, and hidden elements
    for tag in soup(["script", "style", "ix:header", "ix:hidden"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    # Collapse blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def _extract_section(text: str, section_label: str, patterns: list[str]) -> str | None:
    """Extract the body text of a named section, skipping table-of-contents references.

    Modern 10-K HTML filings have many cross-references to "Item 7" scattered through
    the document before the actual MD&A section appears. We try every match of every
    pattern and return the first extraction that is ≥ 500 words (the real section body),
    discarding short matches (TOC entries, cross-references).
    """
    for pat in patterns:
        for m in re.finditer(pat, text, re.IGNORECASE):
            start = m.start()
            search_from = text.find("\n", start + 1)
            next_item = _NEXT_ITEM.search(text, search_from)
            end = next_item.start() if next_item else len(text)
            section_text = text[start:end].strip()
            # 500-word minimum distinguishes real section body from TOC / cross-references
            if len(section_text.split()) >= 500:
                return section_text
    return None


def _chunk_text(text: str, chunk_words: int = _CHUNK_WORDS, overlap: int = _OVERLAP_WORDS) -> list[str]:
    """Split text into overlapping word-count-bounded chunks."""
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunk = words[i : i + chunk_words]
        chunks.append(" ".join(chunk))
        i += chunk_words - overlap
    return [c for c in chunks if len(c.split()) >= 50]  # drop tiny tail chunks


def extract_narrative_chunks(
    company: str,
    cik: str,
    accession: str,
    form: str,
    primary_doc: str,
) -> list[NarrativeChunk]:
    """Download a filing, extract narrative sections, and return NarrativeChunks."""
    html = _fetch_filing_html(cik, accession, primary_doc)
    text = _clean_text(html)
    nodash = accession.replace("-", "")
    source_url = f"{_SEC_ARCHIVE}/{int(cik)}/{nodash}/"

    chunks: list[NarrativeChunk] = []
    for section_label, patterns in SECTIONS.items():
        section_text = _extract_section(text, section_label, patterns)
        if section_text is None:
            continue
        for chunk_text in _chunk_text(section_text):
            chunks.append(
                NarrativeChunk(
                    company=company,
                    cik=cik,
                    section=section_label,
                    text=chunk_text,
                    form=form,
                    accession=accession,
                    source_url=source_url,
                    item_ref=_item_ref(section_label, form),
                )
            )
    return chunks


def _item_ref(section: str, form: str) -> str:
    """Return the SEC Item reference for a section label."""
    mapping = {
        "MD&A": "Item 7" if form == "10-K" else "Item 2",
        "Risk Factors": "Item 1A",
        "Business": "Item 1",
    }
    return mapping.get(section, "")


def ingest_all_filings(
    companies: dict[str, str],  # {ticker: cik}
    filings_map: dict[str, list[dict]],  # {ticker: [{accessionNumber, form, primaryDocument, filingDate}]}
) -> list[NarrativeChunk]:
    """Ingest narrative chunks for all filings across all companies."""
    all_chunks: list[NarrativeChunk] = []
    for ticker, filings in filings_map.items():
        cik = companies[ticker]
        for f in filings:
            accn = f["accessionNumber"]
            form = f["form"]
            doc = f["primaryDocument"]
            print(f"  Ingesting {ticker} {form} {f['filingDate']} ({accn})…", flush=True)
            chunks = extract_narrative_chunks(ticker, cik, accn, form, doc)
            print(f"    → {len(chunks)} chunks across {len(set(c.section for c in chunks))} sections")
            all_chunks.extend(chunks)
    return all_chunks
