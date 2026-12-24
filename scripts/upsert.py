#!/usr/bin/env python3
"""Idempotently upsert a paper entry into data/papers.json keyed by slug.

Supports:
  - JSON payload via --payload-file, --payload-json, --payload-env, or stdin
  - Individual CLI flags (--slug, --title, --date, etc.)
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_PATH = REPO_ROOT / "data" / "papers.json"

GITHUB_USER = "parishwolfe"
CANONICAL_DOMAIN = "https://parishwolfe.com"


def _clean_opt_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _clean_abstract(raw: Any) -> str:
    text = str(raw or "")
    text = re.sub(r"<p[^>]*>\s*Read online:.*?</p>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\bRead online:\s*https?://\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_entry(payload: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize an incoming paper payload into the canonical data/papers.json schema."""
    base = dict(existing or {})

    slug = _clean_opt_str(payload.get("slug")) or _clean_opt_str(base.get("slug"))
    if not slug:
        raise ValueError("Payload must include a non-empty 'slug'.")

    title = _clean_opt_str(payload.get("title")) or _clean_opt_str(base.get("title"))
    if not title:
        raise ValueError(f"Payload for '{slug}' must include a non-empty 'title'.")

    subtitle = _clean_opt_str(payload.get("subtitle"))
    if subtitle and subtitle.lower() not in title.lower():
        title = f"{title}: {subtitle}"

    date_val = (
        _clean_opt_str(payload.get("date"))
        or _clean_opt_str(payload.get("date_published"))
        or _clean_opt_str(payload.get("publication_date"))
        or _clean_opt_str(base.get("date"))
    )
    if not date_val or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_val):
        raise ValueError(f"Payload for '{slug}' must include 'date' in YYYY-MM-DD format (got {date_val!r}).")

    # DOIs (accept 'doi' alias from pipeline dispatch payloads)
    concept_doi = (
        _clean_opt_str(payload.get("concept_doi"))
        if "concept_doi" in payload
        else _clean_opt_str(base.get("concept_doi"))
    )
    if "version_doi" in payload:
        version_doi = _clean_opt_str(payload.get("version_doi"))
    elif "doi" in payload:
        version_doi = _clean_opt_str(payload.get("doi"))
    else:
        version_doi = _clean_opt_str(base.get("version_doi"))

    raw_status = _clean_opt_str(payload.get("status")) or _clean_opt_str(base.get("status"))
    if raw_status and raw_status.lower() not in ("published", "unminted"):
        raise ValueError(f"Invalid status {raw_status!r}; expected 'published' or 'unminted'.")

    if raw_status:
        status = raw_status.lower()
    else:
        status = "published" if (concept_doi or version_doi) else "unminted"

    if status == "unminted":
        concept_doi = None
        version_doi = None
        doi_url = None
    else:
        primary_doi = concept_doi or version_doi
        if not primary_doi:
            raise ValueError(f"Published paper '{slug}' requires 'concept_doi' or 'version_doi'.")
        doi_url = (
            _clean_opt_str(payload.get("doi_url"))
            if "doi_url" in payload
            else _clean_opt_str(base.get("doi_url"))
        ) or f"https://doi.org/{primary_doi}"

    provenance = (
        _clean_opt_str(payload.get("provenance"))
        or _clean_opt_str(base.get("provenance"))
        or "pipeline"
    )
    if provenance not in ("pipeline", "pre-pipeline"):
        raise ValueError(f"Invalid provenance {provenance!r}; expected 'pipeline' or 'pre-pipeline'.")

    domain = CANONICAL_DOMAIN.rstrip("/")

    if "repo_url" in payload:
        repo_url = _clean_opt_str(payload.get("repo_url"))
    else:
        repo_url = _clean_opt_str(base.get("repo_url")) or f"https://github.com/{GITHUB_USER}/{slug}"

    if "page_url" in payload:
        page_url = _clean_opt_str(payload.get("page_url"))
    elif "pages_url" in payload:
        page_url = _clean_opt_str(payload.get("pages_url"))
    else:
        page_url = _clean_opt_str(base.get("page_url")) or f"{domain}/{slug}/"

    if "pdf_url" in payload:
        pdf_url = _clean_opt_str(payload.get("pdf_url"))
    elif _clean_opt_str(payload.get("pdf_filename")):
        pdf_url = f"{domain}/{slug}/{_clean_opt_str(payload.get('pdf_filename'))}"
    elif _clean_opt_str(payload.get("title_slug")):
        pdf_url = f"{domain}/{slug}/{_clean_opt_str(payload.get('title_slug'))}.pdf"
    else:
        pdf_url = _clean_opt_str(base.get("pdf_url"))

    if "abstract" in payload:
        abstract = _clean_abstract(payload.get("abstract"))
    else:
        abstract = _clean_abstract(base.get("abstract"))

    if "note" in payload:
        note = _clean_opt_str(payload.get("note"))
    else:
        note = _clean_opt_str(base.get("note"))

    entry: dict[str, Any] = {
        "slug": slug,
        "title": title,
        "date": date_val,
        "status": status,
        "provenance": provenance,
        "concept_doi": concept_doi,
        "version_doi": version_doi,
        "doi_url": doi_url,
        "page_url": page_url,
        "pdf_url": pdf_url,
        "repo_url": repo_url,
        "abstract": abstract,
    }
    if note:
        entry["note"] = note
    return entry


def upsert_paper(data_path: Path, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Merge payload into data/papers.json keyed by slug. Returns (action, normalized_entry)."""
    if data_path.is_file():
        papers = json.loads(data_path.read_text(encoding="utf-8"))
        if not isinstance(papers, list):
            raise ValueError(f"{data_path} must contain a JSON array.")
    else:
        papers = []

    incoming_slug = _clean_opt_str(payload.get("slug"))
    if not incoming_slug:
        raise ValueError("Payload must include a non-empty 'slug'.")

    existing_idx: int | None = None
    for idx, item in enumerate(papers):
        if isinstance(item, dict) and str(item.get("slug") or "") == incoming_slug:
            existing_idx = idx
            break

    existing_entry = papers[existing_idx] if existing_idx is not None else None
    normalized = normalize_entry(payload, existing=existing_entry)

    if existing_idx is not None:
        papers[existing_idx] = normalized
        action = "updated"
    else:
        papers.append(normalized)
        action = "inserted"

    # Sort deterministically: date descending, slug ascending
    papers.sort(key=lambda item: str(item.get("slug") or ""))
    papers.sort(key=lambda item: str(item.get("date") or ""), reverse=True)

    data_path.parent.mkdir(parents=True, exist_ok=True)
    data_path.write_text(json.dumps(papers, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return action, normalized


def _load_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if args.payload_file:
        raw = args.payload_file.read_text(encoding="utf-8").strip()
        if raw:
            payload = json.loads(raw)
    elif args.payload_json:
        raw = args.payload_json.strip()
        if raw:
            payload = json.loads(raw)
    elif args.payload_env:
        raw = os.environ.get(args.payload_env, "").strip()
        if raw:
            payload = json.loads(raw)
    elif not sys.stdin.isatty():
        raw = sys.stdin.read().strip()
        if raw:
            payload = json.loads(raw)

    if not isinstance(payload, dict):
        raise ValueError("Payload JSON must be an object.")

    # Overlay explicit CLI flags when provided
    flag_map = {
        "slug": args.slug,
        "title": args.title,
        "date": args.date,
        "status": args.status,
        "provenance": args.provenance,
        "concept_doi": args.concept_doi,
        "version_doi": args.version_doi,
        "doi_url": args.doi_url,
        "page_url": args.page_url,
        "pdf_url": args.pdf_url,
        "repo_url": args.repo_url,
        "abstract": args.abstract,
        "note": args.note,
    }
    for key, val in flag_map.items():
        if val is not None:
            payload[key] = val if val != "" else None
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Idempotently upsert a paper entry into data/papers.json.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Path to data/papers.json")
    parser.add_argument("--payload-file", type=Path, default=None, help="Path to JSON payload file")
    parser.add_argument("--payload-json", default=None, help="Inline JSON payload string")
    parser.add_argument("--payload-env", default=None, help="Environment variable holding JSON payload")
    parser.add_argument("--slug", default=None)
    parser.add_argument("--title", default=None)
    parser.add_argument("--date", default=None)
    parser.add_argument("--status", default=None, choices=["published", "unminted"])
    parser.add_argument("--provenance", default=None, choices=["pipeline", "pre-pipeline"])
    parser.add_argument("--concept-doi", default=None)
    parser.add_argument("--version-doi", default=None)
    parser.add_argument("--doi-url", default=None)
    parser.add_argument("--page-url", default=None)
    parser.add_argument("--pdf-url", default=None)
    parser.add_argument("--repo-url", default=None)
    parser.add_argument("--abstract", default=None)
    parser.add_argument("--note", default=None)
    args = parser.parse_args(argv)

    payload = _load_payload(args)
    action, entry = upsert_paper(args.data.resolve(), payload)
    print(json.dumps({"action": action, "slug": entry["slug"], "status": entry["status"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
