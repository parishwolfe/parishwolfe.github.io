#!/usr/bin/env python3
"""Static site generator for parishwolfe.github.io / parishwolfe.com.

Reads data/papers.json and generates at the repository root:
  - index.html   (typography-first research hub, accessible & dark-mode aware)
  - sitemap.xml  (valid XML sitemap for root + all paper page_url and pdf_url)
  - papers.bib   (BibTeX @misc entries for all published papers with Zenodo DOIs)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_PATH = REPO_ROOT / "data" / "papers.json"

AUTHOR_NAME = "Parish Wolfe"
AUTHOR_FAMILY = "Wolfe"
AUTHOR_GIVEN = "Parish"
AUTHOR_ORCID = "0009-0001-6178-0720"
AUTHOR_ORCID_URL = "https://orcid.org/0009-0001-6178-0720"
AUTHOR_GITHUB_USER = "parishwolfe"
AUTHOR_GITHUB_URL = "https://github.com/parishwolfe"
ZENODO_AUTHOR_SEARCH_URL = (
    "https://zenodo.org/search?q=metadata.creators.person_or_org.identifiers.identifier%3A0009-0001-6178-0720"
)
CANONICAL_ROOT_URL = "https://parishwolfe.com/"
CANONICAL_DOMAIN_HOST = "parishwolfe.com"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"


def load_papers(data_path: Path) -> list[dict[str, Any]]:
    if not data_path.is_file():
        raise FileNotFoundError(f"Data file not found: {data_path}")
    raw = json.loads(data_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("data/papers.json must be a JSON array.")
    papers = [dict(item) for item in raw if isinstance(item, dict)]
    # Sort deterministically: date descending, slug ascending
    papers.sort(key=lambda item: str(item.get("slug") or ""))
    papers.sort(key=lambda item: str(item.get("date") or ""), reverse=True)
    return papers


def _bibtex_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _assign_cite_keys(papers: list[dict[str, Any]]) -> dict[str, str]:
    """Generate deterministic, unique BibTeX keys (e.g., wolfe2026agnostic)."""
    used: set[str] = set()
    keys: dict[str, str] = {}
    for paper in papers:
        slug = str(paper.get("slug") or "paper")
        year = str(paper.get("date") or "")[:4]
        if not re.fullmatch(r"\d{4}", year):
            year = str(dt.datetime.now(dt.timezone.utc).year)
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", slug) if w.lower() not in ("paper", "document")]
        first = words[0] if words else "work"
        base = f"{AUTHOR_FAMILY.lower()}{year}{first}"
        candidate = base
        if candidate in used and len(words) > 1:
            candidate = f"{base}{words[1]}"
        suffix_idx = 2
        while candidate in used:
            candidate = f"{base}{suffix_idx}"
            suffix_idx += 1
        used.add(candidate)
        keys[slug] = candidate
    return keys


def _primary_doi(paper: dict[str, Any]) -> str | None:
    for field in ("concept_doi", "version_doi"):
        val = str(paper.get(field) or "").strip()
        if val:
            return val
    return None


def _is_published(paper: dict[str, Any]) -> bool:
    return str(paper.get("status") or "").strip().lower() == "published" and _primary_doi(paper) is not None


def format_bibtex_entry(paper: dict[str, Any], cite_key: str) -> str:
    doi = _primary_doi(paper)
    if not doi:
        return ""
    year = str(paper.get("date") or "")[:4]
    title = _bibtex_escape(str(paper.get("title") or paper.get("slug") or ""))
    url = str(paper.get("doi_url") or f"https://doi.org/{doi}").strip()
    lines = [
        f"@misc{{{cite_key},",
        f"  author       = {{{AUTHOR_FAMILY}, {AUTHOR_GIVEN}}},",
        f"  title        = {{{{{title}}}}},",
        f"  year         = {{{year}}},",
        "  publisher    = {Zenodo},",
        f"  doi          = {{{doi}}},",
        f"  url          = {{{url}}}",
        "}",
    ]
    return "\n".join(lines)


def render_papers_bib(papers: list[dict[str, Any]], cite_keys: dict[str, str]) -> str:
    entries: list[str] = []
    for paper in papers:
        if not _is_published(paper):
            continue
        slug = str(paper.get("slug") or "")
        entry = format_bibtex_entry(paper, cite_keys[slug])
        if entry:
            entries.append(entry)
    header = (
        f"% Auto-generated bibliography for {AUTHOR_NAME} (ORCID: {AUTHOR_ORCID})\n"
        f"% Source: {CANONICAL_ROOT_URL}\n"
    )
    if not entries:
        return header
    return header + "\n" + "\n\n".join(entries) + "\n"


def render_sitemap_xml(papers: list[dict[str, Any]]) -> str:
    dates = [str(p.get("date") or "").strip() for p in papers if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(p.get("date") or "").strip())]
    latest_date = max(dates) if dates else dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    url_entries: list[tuple[str, str, str]] = [(CANONICAL_ROOT_URL, latest_date, "1.0")]
    seen_locs: set[str] = {CANONICAL_ROOT_URL}

    for paper in papers:
        lastmod = str(paper.get("date") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod):
            lastmod = latest_date
        for field, priority in (("page_url", "0.9"), ("pdf_url", "0.8")):
            loc = str(paper.get(field) or "").strip()
            if not loc or loc in seen_locs:
                continue
            if urlparse(loc).netloc.lower() != CANONICAL_DOMAIN_HOST:
                continue
            seen_locs.add(loc)
            url_entries.append((loc, lastmod, priority))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, lastmod, priority in url_entries:
        lines.extend(
            [
                "  <url>",
                f"    <loc>{html.escape(loc, quote=False)}</loc>",
                f"    <lastmod>{html.escape(lastmod, quote=False)}</lastmod>",
                f"    <priority>{priority}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")
    xml_text = "\n".join(lines) + "\n"
    # Validate XML well-formedness before returning
    ET.fromstring(xml_text)
    return xml_text


def _human_date(iso_date: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso_date.strip())
    if not m:
        return iso_date
    try:
        parsed = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return parsed.strftime("%B %d, %Y").replace(" 0", " ")
    except ValueError:
        return iso_date


def _site_href(url: str) -> str:
    """Convert canonical-domain URLs to root-relative paths so links work on both
    parishwolfe.github.io and parishwolfe.com seamlessly."""
    parsed = urlparse(url)
    if parsed.netloc.lower() == CANONICAL_DOMAIN_HOST and parsed.path.startswith("/"):
        return parsed.path
    return url


def _split_concise_abstract(abstract: str, max_chars: int = 380) -> tuple[str, str]:
    """Return (lead, remainder). Splits cleanly on sentence boundary when abstract is long."""
    text = re.sub(r"\s+", " ", abstract or "").strip()
    if len(text) <= max_chars + 40:
        return text, ""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    lead_parts: list[str] = []
    total = 0
    for idx, sent in enumerate(sentences):
        projected = total + (1 if lead_parts else 0) + len(sent)
        if lead_parts and projected > max_chars:
            remainder = " ".join(sentences[idx:]).strip()
            return " ".join(lead_parts), remainder
        lead_parts.append(sent)
        total = projected
    return text, ""


def _render_paper_card(paper: dict[str, Any], cite_key: str) -> str:
    slug = str(paper.get("slug") or "")
    title = str(paper.get("title") or slug)
    date_iso = str(paper.get("date") or "")
    date_label = _human_date(date_iso)
    published = _is_published(paper)
    concept_doi = str(paper.get("concept_doi") or "").strip() or None
    version_doi = str(paper.get("version_doi") or "").strip() or None
    primary_doi = concept_doi or version_doi
    doi_url = str(paper.get("doi_url") or (f"https://doi.org/{primary_doi}" if primary_doi else "")).strip() or None
    page_url = str(paper.get("page_url") or "").strip() or None
    pdf_url = str(paper.get("pdf_url") or "").strip() or None
    repo_url = str(paper.get("repo_url") or "").strip() or None
    abstract = str(paper.get("abstract") or "").strip()

    status_class = "badge-published" if published else "badge-unminted"
    status_label = "Published" if published else "Unminted"

    doi_meta_html = ""
    if published and primary_doi and doi_url:
        title_attr = (
            f' title="Concept DOI (resolves to latest version; version DOI: {html.escape(version_doi)})"'
            if (concept_doi and version_doi and concept_doi != version_doi)
            else ""
        )
        doi_meta_html = (
            f'<span class="meta-sep" aria-hidden="true">&middot;</span>'
            f'<a class="doi-inline" href="{html.escape(doi_url)}"{title_attr}>'
            f'DOI: {html.escape(primary_doi)}</a>'
        )

    title_inner = html.escape(title)
    if page_url:
        title_html = f'<a href="{html.escape(_site_href(page_url))}">{title_inner}</a>'
    elif pdf_url:
        title_html = f'<a href="{html.escape(_site_href(pdf_url))}">{title_inner}</a>'
    elif repo_url:
        title_html = f'<a href="{html.escape(repo_url)}">{title_inner}</a>'
    else:
        title_html = title_inner

    note = str(paper.get("note") or "").strip()
    note_html = f'        <p class="paper-note">{html.escape(note)}</p>' if note else ""

    abstract_html = ""
    if abstract:
        lead, remainder = _split_concise_abstract(abstract)
        if remainder:
            abstract_html = (
                f'        <p class="paper-abstract">{html.escape(lead)}</p>\n'
                f'        <details class="abstract-more">\n'
                f'          <summary>Read full abstract</summary>\n'
                f'          <p>{html.escape(remainder)}</p>\n'
                f'        </details>'
            )
        else:
            abstract_html = f'        <p class="paper-abstract">{html.escape(lead)}</p>'

    actions: list[str] = []
    if page_url:
        page_host = urlparse(page_url).netloc.lower()
        read_label = "Read on LinkedIn" if page_host.endswith("linkedin.com") else "Read"
        actions.append(
            f'<a class="btn btn-primary" href="{html.escape(_site_href(page_url))}">{read_label}</a>'
        )
    if pdf_url:
        actions.append(
            f'<a class="btn" href="{html.escape(_site_href(pdf_url))}">PDF</a>'
        )
    if published and doi_url:
        actions.append(
            f'<a class="btn" href="{html.escape(doi_url)}">Zenodo DOI</a>'
        )
    if repo_url:
        actions.append(
            f'<a class="btn" href="{html.escape(repo_url)}">GitHub</a>'
        )

    bibtex_html = ""
    if published and primary_doi:
        bib_text = format_bibtex_entry(paper, cite_key)
        bib_id = f"bib-{re.sub(r'[^A-Za-z0-9_-]', '-', slug)}"
        actions.append(
            f'<button type="button" class="btn btn-bib" aria-expanded="false" '
            f'aria-controls="{html.escape(bib_id)}" data-bib-target="{html.escape(bib_id)}">BibTeX</button>'
        )
        bibtex_html = (
            f'        <div class="bib-panel" id="{html.escape(bib_id)}" hidden>\n'
            f'          <div class="bib-panel-header">\n'
            f'            <span>BibTeX &middot; <code>{html.escape(cite_key)}</code></span>\n'
            f'            <button type="button" class="copy-btn" data-copy-from="{html.escape(bib_id)}-code">Copy</button>\n'
            f'          </div>\n'
            f'          <pre id="{html.escape(bib_id)}-code"><code>{html.escape(bib_text)}</code></pre>\n'
            f'        </div>'
        )

    actions_block = ""
    if actions:
        actions_block = (
            '        <nav class="actions" aria-label="Paper links">\n'
            + "\n".join(f"          {a}" for a in actions)
            + "\n        </nav>"
        )

    parts = [
        f'      <article class="paper-card" id="{html.escape(slug)}">',
        '        <div class="paper-meta">',
        f'          <time datetime="{html.escape(date_iso)}">{html.escape(date_label)}</time>',
        f'          <span class="status-badge {status_class}">{status_label}</span>',
    ]
    if doi_meta_html:
        parts.append(f"          {doi_meta_html}")
    parts.extend(
        [
            "        </div>",
            f'        <h3 class="paper-title">{title_html}</h3>',
        ]
    )
    if abstract_html:
        parts.append(abstract_html)
    if note_html:
        parts.append(note_html)
    if actions_block:
        parts.append(actions_block)
    if bibtex_html:
        parts.append(bibtex_html)
    parts.append("      </article>")
    return "\n".join(parts)


def _build_json_ld(papers: list[dict[str, Any]]) -> str:
    items: list[dict[str, Any]] = []
    for idx, paper in enumerate(papers, start=1):
        article: dict[str, Any] = {
            "@type": "ScholarlyArticle",
            "name": paper.get("title"),
            "headline": paper.get("title"),
            "datePublished": paper.get("date"),
            "author": {
                "@type": "Person",
                "name": AUTHOR_NAME,
                "identifier": AUTHOR_ORCID_URL,
                "url": CANONICAL_ROOT_URL,
            },
        }
        if paper.get("abstract"):
            article["abstract"] = paper["abstract"]
        if paper.get("page_url"):
            article["url"] = paper["page_url"]
        if paper.get("pdf_url"):
            article["encoding"] = {
                "@type": "MediaObject",
                "contentUrl": paper["pdf_url"],
                "encodingFormat": "application/pdf",
            }
        if paper.get("repo_url"):
            article["codeRepository"] = paper["repo_url"]
        primary_doi = _primary_doi(paper)
        if _is_published(paper) and primary_doi:
            article["identifier"] = {
                "@type": "PropertyValue",
                "propertyID": "DOI",
                "value": primary_doi,
            }
            article["sameAs"] = paper.get("doi_url") or f"https://doi.org/{primary_doi}"
            article["publisher"] = {
                "@type": "Organization",
                "name": "Zenodo",
                "url": "https://zenodo.org",
            }
        items.append({"@type": "ListItem", "position": idx, "item": article})

    graph = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": f"{AUTHOR_NAME} — Research",
        "description": (
            f"Independent theoretical research papers and publications by {AUTHOR_NAME} "
            f"(ORCID {AUTHOR_ORCID})."
        ),
        "url": CANONICAL_ROOT_URL,
        "author": {
            "@type": "Person",
            "name": AUTHOR_NAME,
            "givenName": AUTHOR_GIVEN,
            "familyName": AUTHOR_FAMILY,
            "identifier": AUTHOR_ORCID_URL,
            "url": CANONICAL_ROOT_URL,
            "sameAs": [AUTHOR_ORCID_URL, AUTHOR_GITHUB_URL],
        },
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(items),
            "itemListElement": items,
        },
    }
    return json.dumps(graph, indent=2, ensure_ascii=False).replace("</", "<\\/")


def render_index_html(papers: list[dict[str, Any]], cite_keys: dict[str, str]) -> str:
    published_papers = [p for p in papers if _is_published(p)]
    unminted_papers = [p for p in papers if not _is_published(p)]

    meta_description = (
        f"Independent theoretical research and published papers by {AUTHOR_NAME} "
        f"(ORCID {AUTHOR_ORCID}), with direct HTML reading editions, PDFs, Zenodo DOIs, "
        f"source repositories, and BibTeX citations."
    )
    json_ld_str = _build_json_ld(papers)

    published_cards = "\n".join(_render_paper_card(p, cite_keys[str(p.get("slug") or "")]) for p in published_papers)
    unminted_cards = "\n".join(_render_paper_card(p, cite_keys[str(p.get("slug") or "")]) for p in unminted_papers)

    sections: list[str] = []
    if published_papers:
        sections.append(
            f"""    <section class="paper-section" aria-labelledby="published-heading">
      <div class="section-header">
        <h2 id="published-heading">Published Works</h2>
        <span class="section-count">{len(published_papers)} {"paper" if len(published_papers) == 1 else "papers"}</span>
      </div>
      <div class="paper-list">
{published_cards}
      </div>
    </section>"""
        )

    if unminted_papers:
        sections.append(
            f"""    <section class="paper-section" aria-labelledby="unminted-heading">
      <div class="section-header">
        <h2 id="unminted-heading">Unminted Works</h2>
        <span class="section-count">{len(unminted_papers)} {"work" if len(unminted_papers) == 1 else "works"}</span>
      </div>
      <div class="paper-list">
{unminted_cards}
      </div>
    </section>"""
        )

    if not sections:
        sections.append(
            """    <section class="paper-section">
      <p class="empty-state">No papers listed yet.</p>
    </section>"""
        )

    main_sections_html = "\n\n".join(sections)
    current_year = max(
        [int(str(p.get("date") or "0000")[:4]) for p in papers if re.fullmatch(r"\d{4}", str(p.get("date") or "")[:4])]
        or [dt.datetime.now(dt.timezone.utc).year]
    )

    orcid_svg = (
        '<svg class="icon-orcid" viewBox="0 0 256 256" width="16" height="16" aria-hidden="true">'
        '<circle cx="128" cy="128" r="128" fill="#A6CE39"/>'
        '<path fill="#ffffff" d="M86.3 186.2H70.9V79.1h15.4v107.1zM108.9 79.1h41.6c39.6 0 57 28.3 57 53.6 0 27.5-21.5 53.6-56.8 53.6h-41.8V79.1zm15.4 93.3h24.5c34.9 0 42.9-26.5 42.9-39.7C191.7 111.2 178 93 148 93h-23.7v79.4zM88.7 56.8c0 5.5-4.5 10.1-10.1 10.1s-10.1-4.6-10.1-10.1c0-5.6 4.5-10.1 10.1-10.1s10.1 4.6 10.1 10.1z"/>'
        "</svg>"
    )
    github_svg = (
        '<svg class="icon-gh" viewBox="0 0 16 16" width="15" height="15" fill="currentColor" aria-hidden="true">'
        '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 '
        '0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 '
        '1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 '
        '0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 '
        '1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 '
        '0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 '
        '8.013 0 0016 8c0-4.42-3.58-8-8-8z"/>'
        "</svg>"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(AUTHOR_NAME)} — Research</title>
  <meta name="description" content="{html.escape(meta_description)}">
  <meta name="author" content="{html.escape(AUTHOR_NAME)}">
  <link rel="canonical" href="{html.escape(CANONICAL_ROOT_URL)}">
  <link rel="alternate" type="application/x-bibtex" title="BibTeX Bibliography" href="papers.bib">

  <!-- OpenGraph -->
  <meta property="og:type" content="website">
  <meta property="og:title" content="{html.escape(AUTHOR_NAME)} — Research">
  <meta property="og:description" content="{html.escape(meta_description)}">
  <meta property="og:url" content="{html.escape(CANONICAL_ROOT_URL)}">
  <meta property="og:site_name" content="{html.escape(AUTHOR_NAME)}">

  <!-- Twitter Card -->
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{html.escape(AUTHOR_NAME)} — Research">
  <meta name="twitter:description" content="{html.escape(meta_description)}">

  <!-- Schema.org JSON-LD -->
  <script type="application/ld+json">
{json_ld_str}
  </script>

  <style>
    :root {{
      --bg: #faf9f6;
      --surface: #ffffff;
      --text: #1c1b18;
      --muted: #5a574f;
      --accent: #1d4ed8;
      --accent-soft: #eff4ff;
      --border: #e4e1d8;
      --code-bg: #f4f2ec;
      --badge-pub-bg: #edf7ed;
      --badge-pub-text: #1b5e20;
      --badge-pub-border: #c8e6c9;
      --badge-unm-bg: #f3f1eb;
      --badge-unm-text: #5a574f;
      --badge-unm-border: #dedad0;
      --max-w: 48rem;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #121316;
        --surface: #191b20;
        --text: #e8e6df;
        --muted: #9d9a90;
        --accent: #7aa2ff;
        --accent-soft: #1e2638;
        --border: #2b2e37;
        --code-bg: #20232b;
        --badge-pub-bg: #16291b;
        --badge-pub-text: #86d896;
        --badge-pub-border: #25472d;
        --badge-unm-bg: #22252d;
        --badge-unm-text: #a9a69d;
        --badge-unm-border: #333744;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
      line-height: 1.68;
      font-size: 18px;
      -webkit-font-smoothing: antialiased;
    }}
    .container {{
      max-width: var(--max-w);
      margin: 0 auto;
      padding: 3.25rem 1.5rem 5rem;
    }}
    header.site-header {{
      border-bottom: 1px solid var(--border);
      padding-bottom: 2rem;
      margin-bottom: 2.5rem;
    }}
    .header-top {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1.5rem;
      margin-bottom: 1.25rem;
    }}
    .header-intro {{
      min-width: 0;
      flex: 0 1 25rem;
    }}
    .header-mark {{
      flex: 1 0 auto;
      display: flex;
      justify-content: center;
      align-items: center;
      padding-right: 1.25rem;
    }}
    .site-rocket {{
      display: block;
      width: 112px;
      height: 112px;
      object-fit: contain;
    }}
    @media (prefers-color-scheme: dark) {{
      .site-rocket {{
        filter: drop-shadow(0 0 1.5px rgba(255, 255, 255, 0.28));
      }}
    }}
    .kicker {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.78rem;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 0.5rem;
    }}
    h1.site-title {{
      font-size: clamp(2rem, 4.2vw, 2.75rem);
      line-height: 1.15;
      margin: 0 0 0.65rem;
      font-weight: 700;
      letter-spacing: -0.02em;
    }}
    p.site-bio {{
      margin: 0;
      color: var(--muted);
      font-size: 1.05rem;
      max-width: 40rem;
    }}
    .identity-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.6rem;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.86rem;
    }}
    .id-pill {{
      display: inline-flex;
      align-items: center;
      gap: 0.42rem;
      padding: 0.34rem 0.72rem;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      text-decoration: none;
      font-weight: 500;
      transition: border-color 0.15s ease, color 0.15s ease;
    }}
    .id-pill:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .icon-orcid, .icon-gh {{
      flex-shrink: 0;
    }}
    .paper-section {{
      margin-bottom: 3rem;
    }}
    .section-header {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 1rem;
      margin-bottom: 1.25rem;
    }}
    .section-header h2 {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.82rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
      margin: 0;
    }}
    .section-count {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    .paper-list {{
      display: flex;
      flex-direction: column;
      gap: 1.35rem;
    }}
    article.paper-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 1.45rem 1.6rem;
      transition: border-color 0.15s ease;
    }}
    article.paper-card:hover {{
      border-color: color-mix(in srgb, var(--accent) 40%, var(--border));
    }}
    .paper-meta {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.82rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.45rem 0.6rem;
      margin-bottom: 0.55rem;
    }}
    .meta-sep {{
      opacity: 0.55;
    }}
    .status-badge {{
      display: inline-block;
      padding: 0.12rem 0.52rem;
      border-radius: 999px;
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.03em;
      text-transform: uppercase;
      border: 1px solid transparent;
    }}
    .badge-published {{
      background: var(--badge-pub-bg);
      color: var(--badge-pub-text);
      border-color: var(--badge-pub-border);
    }}
    .badge-unminted {{
      background: var(--badge-unm-bg);
      color: var(--badge-unm-text);
      border-color: var(--badge-unm-border);
    }}
    .doi-inline {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.78rem;
      color: var(--muted);
      text-decoration: none;
    }}
    .doi-inline:hover {{
      color: var(--accent);
      text-decoration: underline;
    }}
    h3.paper-title {{
      font-size: 1.28rem;
      line-height: 1.3;
      margin: 0 0 0.7rem;
      font-weight: 700;
      letter-spacing: -0.01em;
    }}
    h3.paper-title a {{
      color: var(--text);
      text-decoration: none;
    }}
    h3.paper-title a:hover {{
      color: var(--accent);
    }}
    p.paper-abstract {{
      margin: 0;
      font-size: 0.96rem;
      line-height: 1.64;
      color: var(--muted);
    }}
    details.abstract-more {{
      margin-top: 0.4rem;
      font-size: 0.95rem;
      color: var(--muted);
    }}
    details.abstract-more summary {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.82rem;
      color: var(--accent);
      cursor: pointer;
      user-select: none;
      list-style: none;
      display: inline-block;
    }}
    details.abstract-more summary::-webkit-details-marker {{
      display: none;
    }}
    details.abstract-more summary:hover {{
      text-decoration: underline;
    }}
    details.abstract-more[open] summary {{
      margin-bottom: 0.45rem;
    }}
    details.abstract-more p {{
      margin: 0;
      line-height: 1.64;
    }}
    p.paper-note {{
      margin: 0.7rem 0 0;
      padding: 0.3rem 0.75rem;
      border-left: 2px solid var(--border);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.82rem;
      font-style: italic;
      color: var(--muted);
    }}
    .actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-top: 1.1rem;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
      padding: 0.4rem 0.82rem;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--text);
      font-family: inherit;
      font-size: 0.84rem;
      font-weight: 500;
      text-decoration: none;
      cursor: pointer;
      line-height: 1.25;
      transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease;
    }}
    .btn:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .btn-primary {{
      background: var(--accent);
      border-color: var(--accent);
      color: #ffffff;
    }}
    .btn-primary:hover {{
      opacity: 0.92;
      color: #ffffff;
    }}
    .bib-panel {{
      margin-top: 0.95rem;
      border: 1px solid var(--border);
      border-radius: 6px;
      background: var(--code-bg);
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .bib-panel-header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 0.45rem 0.75rem;
      border-bottom: 1px solid var(--border);
      font-size: 0.78rem;
      color: var(--muted);
    }}
    .bib-panel-header code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.78rem;
    }}
    .copy-btn {{
      cursor: pointer;
      padding: 0.22rem 0.62rem;
      border-radius: 5px;
      border: 1px solid var(--accent);
      background: transparent;
      color: var(--accent);
      font-size: 0.76rem;
      font-weight: 600;
    }}
    .copy-btn:hover {{
      background: var(--accent);
      color: #ffffff;
    }}
    .bib-panel pre {{
      margin: 0;
      padding: 0.85rem 0.95rem;
      overflow-x: auto;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.8rem;
      line-height: 1.5;
      color: var(--text);
    }}
    footer.site-footer {{
      margin-top: 3rem;
      padding-top: 1.5rem;
      border-top: 1px solid var(--border);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.84rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 0.75rem;
    }}
    footer.site-footer a {{
      color: var(--accent);
      text-decoration: none;
    }}
    footer.site-footer a:hover {{
      text-decoration: underline;
    }}
    @media (max-width: 600px) {{
      .container {{ padding: 2.25rem 1.1rem 3.5rem; }}
      .header-top {{ gap: 1rem; }}
      .header-intro {{ flex: 1 1 auto; }}
      .header-mark {{ flex: 0 0 auto; padding-right: 0; }}
      .site-rocket {{ width: 76px; height: 76px; }}
      article.paper-card {{ padding: 1.2rem 1.15rem; }}
    }}
    @media print {{
      .actions, .bib-panel {{ display: none !important; }}
      body {{ background: #fff; color: #000; font-size: 11pt; }}
      article.paper-card {{ border: none; border-bottom: 1px solid #ccc; border-radius: 0; padding: 0.9rem 0; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header class="site-header">
      <div class="header-top">
        <div class="header-intro">
          <div class="kicker">Independent Research Archive</div>
          <h1 class="site-title">{html.escape(AUTHOR_NAME)}</h1>
          <p class="site-bio">Open reading editions, archival PDFs, source repositories, and Zenodo DOIs.</p>
        </div>
        <div class="header-mark">
          <img class="site-rocket" src="assets/rocket-58.2825.png" alt="Arctan rocket emblem" width="112" height="112">
        </div>
      </div>
      <div class="identity-bar">
        <a class="id-pill" href="{html.escape(AUTHOR_ORCID_URL)}" rel="me author">{orcid_svg}<span>ORCID: {html.escape(AUTHOR_ORCID)}</span></a>
        <a class="id-pill" href="{html.escape(AUTHOR_GITHUB_URL)}" rel="me">{github_svg}<span>github.com/{html.escape(AUTHOR_GITHUB_USER)}</span></a>
        <a class="id-pill" href="{html.escape(ZENODO_AUTHOR_SEARCH_URL)}">Zenodo Records</a>
        <a class="id-pill" href="papers.bib">All BibTeX</a>
      </div>
    </header>

    <main>
{main_sections_html}
    </main>

    <footer class="site-footer">
      <span>&copy; {current_year} {html.escape(AUTHOR_NAME)} &middot; Papers licensed under <a href="{html.escape(LICENSE_URL)}" rel="license">CC BY 4.0</a> unless noted otherwise</span>
      <span><a href="papers.bib">papers.bib</a> &middot; <a href="sitemap.xml">sitemap.xml</a></span>
    </footer>
  </div>

  <script>
    document.addEventListener("click", function (ev) {{
      var toggle = ev.target.closest("[data-bib-target]");
      if (toggle) {{
        var panel = document.getElementById(toggle.getAttribute("data-bib-target"));
        if (!panel) return;
        var opening = panel.hasAttribute("hidden");
        if (opening) {{
          panel.removeAttribute("hidden");
          toggle.setAttribute("aria-expanded", "true");
        }} else {{
          panel.setAttribute("hidden", "");
          toggle.setAttribute("aria-expanded", "false");
        }}
        return;
      }}
      var copyBtn = ev.target.closest("[data-copy-from]");
      if (copyBtn) {{
        var codeEl = document.getElementById(copyBtn.getAttribute("data-copy-from"));
        var text = codeEl ? codeEl.innerText : "";
        var flash = function () {{
          var orig = copyBtn.textContent;
          copyBtn.textContent = "Copied!";
          setTimeout(function () {{ copyBtn.textContent = orig; }}, 1600);
        }};
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(text).then(flash).catch(function () {{ fallbackCopy(text, flash); }});
        }} else {{
          fallbackCopy(text, flash);
        }}
      }}
    }});
    function fallbackCopy(text, cb) {{
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "absolute";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      try {{ document.execCommand("copy"); cb(); }} finally {{ document.body.removeChild(ta); }}
    }}
  </script>
</body>
</html>
"""


def build_site(data_path: Path, out_dir: Path) -> dict[str, Any]:
    papers = load_papers(data_path)
    cite_keys = _assign_cite_keys(papers)

    index_html = render_index_html(papers, cite_keys)
    sitemap_xml = render_sitemap_xml(papers)
    papers_bib = render_papers_bib(papers, cite_keys)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    (out_dir / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")
    (out_dir / "papers.bib").write_text(papers_bib, encoding="utf-8")

    published_count = sum(1 for p in papers if _is_published(p))
    unminted_count = len(papers) - published_count
    return {
        "total_papers": len(papers),
        "published": published_count,
        "unminted": unminted_count,
        "outputs": [
            str(out_dir / "index.html"),
            str(out_dir / "sitemap.xml"),
            str(out_dir / "papers.bib"),
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build index.html, sitemap.xml, and papers.bib from data/papers.json.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Path to data/papers.json")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT, help="Output directory (default: repo root)")
    args = parser.parse_args(argv)

    result = build_site(args.data.resolve(), args.out_dir.resolve())
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
