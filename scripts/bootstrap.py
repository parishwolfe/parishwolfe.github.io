#!/usr/bin/env python3
"""Bootstrap data/papers.json from Zenodo records and parishwolfe GitHub paper repos.

Steps:
  1. Inspects theoretical-research-pipeline (read-only) to confirm naming/metadata conventions.
  2. Queries Zenodo REST API by author ORCID (plus creator-name supplement for earlier
     pre-pipeline Zenodo deposits lacking an ORCID field).
  3. Lists GitHub repositories for parishwolfe via `gh repo list`.
  4. Joins Zenodo records to GitHub paper repositories by repo URL/slug, DOI, or title,
     inspects each repo's files to determine exact PDF filenames and provenance, and writes
     data/papers.json sorted by date descending.
  5. Preserves any existing manual unminted entries in data/papers.json and prints a clear
     summary of matched papers, unmatched records/repos, and how to add unminted entries.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PAPERS_JSON = DATA_DIR / "papers.json"
DEFAULT_PIPELINE_DIR = Path("/Users/parishwolfe/Documents/GitHub/theoretical-research-pipeline")

AUTHOR_NAME = "Parish Wolfe"
AUTHOR_ZENODO_NAME = "Wolfe, Parish"
AUTHOR_ORCID = "0009-0001-6178-0720"
GITHUB_USER = "parishwolfe"
CANONICAL_DOMAIN = "https://parishwolfe.com"

ZENODO_API_RECORDS = "https://zenodo.org/api/records"
USER_AGENT = "parishwolfe-research-hub/1.0 (+https://github.com/parishwolfe/parishwolfe.github.io)"

EXTRA_BIN_DIRS = [
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    str(Path.home() / ".local" / "bin"),
]

# Repositories belonging to parishwolfe that are infrastructure, never papers
EXCLUDED_REPOS = {
    "parishwolfe.github.io",
    "theoretical-research-pipeline",
    "parishwolfe",
    ".github",
}


def augmented_path() -> str:
    current = os.environ.get("PATH", "").split(":")
    parts: list[str] = []
    for entry in [*EXTRA_BIN_DIRS, *current]:
        if entry and entry not in parts:
            parts.append(entry)
    return ":".join(parts)


def find_gh() -> str:
    gh_bin = shutil.which("gh", path=augmented_path())
    if not gh_bin:
        raise RuntimeError("GitHub CLI ('gh') not found on PATH or standard Homebrew directories.")
    return gh_bin


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _http_get_json(url: str, timeout: int = 30) -> dict[str, Any]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    token = os.environ.get("ZENODO_TOKEN", "").strip()
    if token and url.startswith("https://zenodo.org/"):
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} GET {url}: {body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error GET {url}: {exc.reason}") from exc


def _run_gh(gh_bin: str, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PATH"] = augmented_path()
    proc = subprocess.run(
        [gh_bin, *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"gh {' '.join(args)} failed (exit {proc.returncode}): {detail}")
    return proc


def inspect_pipeline_conventions(pipeline_dir: Path) -> dict[str, Any]:
    """Read theoretical-research-pipeline config to confirm naming & metadata conventions."""
    info: dict[str, Any] = {
        "pipeline_found": False,
        "author_orcid": AUTHOR_ORCID,
        "github_user": GITHUB_USER,
        "repo_slug_pattern": "<kebab-case-title>-paper",
        "pdf_filename_pattern": "<Title_Slug>.pdf",
        "metadata_files": ["paper.yaml", "CITATION.cff", ".zenodo.json"],
    }
    config_py = pipeline_dir / "scripts" / "config.py"
    if not config_py.is_file():
        return info

    text = config_py.read_text(encoding="utf-8", errors="replace")
    info["pipeline_found"] = True
    m_orcid = re.search(r'AUTHOR_ORCID\s*=\s*"([^"]+)"', text)
    if m_orcid:
        info["author_orcid"] = m_orcid.group(1)
    m_user = re.search(r'AUTHOR_GITHUB_USER\s*=\s*"([^"]+)"', text)
    if m_user:
        info["github_user"] = m_user.group(1)
    if "def pdf_pages_url" in text and "{title_slug}.pdf" in text:
        info["pdf_filename_pattern"] = "<Title_Slug>.pdf"
    if "def derive_repo_slug" in text and "-paper" in text:
        info["repo_slug_pattern"] = "<kebab-case-title>-paper"
    return info


def query_zenodo_records(query: str, *, page_size: int = 25) -> list[dict[str, Any]]:
    """Fetch all Zenodo records matching a query using pagination (unauthenticated max size=25)."""
    params = urllib.parse.urlencode({"q": query, "size": str(page_size), "page": "1"})
    next_url: str | None = f"{ZENODO_API_RECORDS}?{params}"
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    while next_url:
        payload = _http_get_json(next_url)
        hits = (payload.get("hits") or {}).get("hits") or []
        for rec in hits:
            rec_id = str(rec.get("id") or "")
            if rec_id and rec_id not in seen_ids:
                seen_ids.add(rec_id)
                records.append(rec)
        next_link = (payload.get("links") or {}).get("next")
        next_url = str(next_link) if next_link and hits else None

    return records


def _record_belongs_to_author(rec: dict[str, Any], orcid: str, github_user: str) -> bool:
    """Confirm a Zenodo record returned by name search genuinely belongs to Parish Wolfe."""
    meta = rec.get("metadata") or {}
    creators = meta.get("creators") or []
    for creator in creators:
        if str(creator.get("orcid") or "").strip() == orcid:
            return True
    # Verify GitHub link / custom repository points to parishwolfe
    gh_prefix = f"https://github.com/{github_user}/".lower()
    pages_prefix = f"https://{github_user}.github.io/".lower()
    for rel in meta.get("related_identifiers") or []:
        ident = str(rel.get("identifier") or "").lower()
        if ident.startswith(gh_prefix) or ident.startswith(pages_prefix):
            return True
    custom_repo = str((meta.get("custom") or {}).get("code:codeRepository") or "").lower()
    if custom_repo.startswith(gh_prefix):
        return True
    desc = str(meta.get("description") or "").lower()
    if pages_prefix in desc or gh_prefix in desc:
        return True
    return False


def fetch_all_zenodo_records(orcid: str, github_user: str) -> tuple[list[dict[str, Any]], int, int]:
    """Query Zenodo by ORCID first, then supplement with author-name query for pre-ORCID deposits."""
    orcid_records = query_zenodo_records(f"creators.orcid:{orcid}")
    by_id: dict[str, dict[str, Any]] = {str(r["id"]): r for r in orcid_records if r.get("id")}

    name_records = query_zenodo_records(f'creators.name:"{AUTHOR_ZENODO_NAME}"')
    supplement_count = 0
    for rec in name_records:
        rec_id = str(rec.get("id") or "")
        if not rec_id or rec_id in by_id:
            continue
        if _record_belongs_to_author(rec, orcid=orcid, github_user=github_user):
            by_id[rec_id] = rec
            supplement_count += 1

    return list(by_id.values()), len(orcid_records), supplement_count


def list_github_repos(gh_bin: str, github_user: str) -> list[dict[str, Any]]:
    proc = _run_gh(
        gh_bin,
        [
            "repo",
            "list",
            github_user,
            "--limit",
            "200",
            "--json",
            "name,url,homepageUrl,description,repositoryTopics",
        ],
    )
    data = json.loads(proc.stdout or "[]")
    return data if isinstance(data, list) else []


def _extract_repo_slug_from_zenodo(rec: dict[str, Any], github_user: str) -> str | None:
    """Extract repository slug from Zenodo related_identifiers, custom fields, or description."""
    meta = rec.get("metadata") or {}
    candidates: list[str] = []

    custom_repo = (meta.get("custom") or {}).get("code:codeRepository")
    if custom_repo:
        candidates.append(str(custom_repo))

    for rel in meta.get("related_identifiers") or []:
        ident = rel.get("identifier")
        if ident:
            candidates.append(str(ident))

    desc = str(meta.get("description") or "")
    candidates.extend(re.findall(r"https?://[^\s\"'<>]+", desc))

    gh_re = re.compile(rf"https?://github\.com/{re.escape(github_user)}/([^/?#]+)", re.IGNORECASE)
    pages_re = re.compile(rf"https?://{re.escape(github_user)}\.github\.io/([^/?#]+)", re.IGNORECASE)

    for url in candidates:
        m = gh_re.search(url)
        if m:
            slug = m.group(1).removesuffix(".git")
            if slug.lower() not in {r.lower() for r in EXCLUDED_REPOS}:
                return slug
        m2 = pages_re.search(url)
        if m2:
            slug = m2.group(1)
            if slug.lower() not in {r.lower() for r in EXCLUDED_REPOS}:
                return slug
    return None


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal pure-Python YAML parser for paper.yaml / CITATION.cff top-level fields."""
    result: dict[str, Any] = {}
    lines = text.splitlines()
    i = 0

    def unquote(s: str) -> Any:
        s = s.strip()
        if not s:
            return ""
        if s in ("null", "Null", "~"):
            return None
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                return s[1:-1]
        if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
            return s[1:-1].replace("''", "'")
        return s

    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped == "---":
            i += 1
            continue
        if raw.startswith(" ") or ":" not in raw:
            i += 1
            continue
        key, rest = raw.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            fold = rest.startswith(">")
            block: list[str] = []
            i += 1
            while i < len(lines):
                ln = lines[i]
                if ln.strip() == "":
                    block.append("")
                    i += 1
                    continue
                if not ln.startswith(" "):
                    break
                block.append(ln.strip())
                i += 1
            result[key] = (" ".join(b for b in block if b) if fold else "\n".join(block)).strip()
            continue
        if rest == "":
            # Skip nested list/map blocks cleanly
            i += 1
            nested_lines: list[str] = []
            while i < len(lines):
                ln = lines[i]
                if ln.strip() and not ln.startswith(" "):
                    break
                nested_lines.append(ln)
                i += 1
            result[key] = "\n".join(nested_lines).strip()
            continue
        result[key] = unquote(rest)
        i += 1
    return result


def clean_abstract(raw_text: str) -> str:
    """Convert HTML/markdown-ish Zenodo description into clean plain text without boilerplate."""
    if not raw_text:
        return ""
    text = raw_text
    # Remove trailing "Read online: ..." paragraphs (HTML or plain text)
    text = re.sub(r"<p[^>]*>\s*Read online:.*?</p>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\bRead online:\s*https?://\S+", " ", text, flags=re.IGNORECASE)
    # Strip remaining HTML tags
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _is_candidate_paper_repo(repo: dict[str, Any], zenodo_slugs_lower: set[str], github_user: str) -> bool:
    name = str(repo.get("name") or "")
    name_l = name.lower()
    if name_l in {r.lower() for r in EXCLUDED_REPOS}:
        return False
    if name_l in zenodo_slugs_lower:
        return True
    if name_l.endswith("-paper") or name_l.endswith("-document"):
        return True
    homepage = str(repo.get("homepageUrl") or "").lower()
    if homepage.startswith(f"https://{github_user}.github.io/{name_l}"):
        return True
    topics = repo.get("repositoryTopics") or []
    topic_names = {str(t.get("name") or "").lower() for t in topics if isinstance(t, dict)}
    if topic_names & {"paper", "research-paper", "academic-paper", "zenodo"}:
        return True
    return False


def inspect_github_repo(gh_bin: str, github_user: str, repo_name: str) -> dict[str, Any]:
    """Inspect a candidate paper repository for paper.yaml, CITATION.cff, PDF filename, and Pages."""
    details: dict[str, Any] = {
        "has_paper_yaml": False,
        "has_citation_cff": False,
        "has_index_html": False,
        "pdf_filename": None,
        "paper_yaml": {},
        "citation_cff": {},
        "pages_enabled": False,
        "dois": [],
    }
    proc = _run_gh(gh_bin, ["api", f"repos/{github_user}/{repo_name}/contents"], check=False)
    if proc.returncode != 0:
        return details

    try:
        entries = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        entries = []

    if not isinstance(entries, list):
        return details

    filenames = [str(e.get("name") or "") for e in entries if isinstance(e, dict) and e.get("type") == "file"]
    filename_set = set(filenames)

    details["has_paper_yaml"] = "paper.yaml" in filename_set
    details["has_citation_cff"] = "CITATION.cff" in filename_set
    details["has_index_html"] = "index.html" in filename_set

    if details["has_paper_yaml"]:
        raw_yaml = _run_gh(
            gh_bin,
            ["api", f"repos/{github_user}/{repo_name}/contents/paper.yaml", "-H", "Accept: application/vnd.github.raw"],
            check=False,
        )
        if raw_yaml.returncode == 0:
            details["paper_yaml"] = _parse_simple_yaml(raw_yaml.stdout)

    if details["has_citation_cff"]:
        raw_cff = _run_gh(
            gh_bin,
            ["api", f"repos/{github_user}/{repo_name}/contents/CITATION.cff", "-H", "Accept: application/vnd.github.raw"],
            check=False,
        )
        if raw_cff.returncode == 0:
            details["citation_cff"] = _parse_simple_yaml(raw_cff.stdout)
            details["dois"].extend(re.findall(r"10\.5281/zenodo\.\d+", raw_cff.stdout))

    yaml_doi = str(details["paper_yaml"].get("doi") or "").strip()
    if yaml_doi:
        details["dois"].append(yaml_doi)
    details["dois"] = sorted(set(details["dois"]))

    # Determine canonical PDF filename
    pdf_files = [f for f in filenames if f.lower().endswith(".pdf")]
    title_slug = str(details["paper_yaml"].get("title_slug") or "").strip()
    if title_slug and f"{title_slug}.pdf" in filename_set:
        details["pdf_filename"] = f"{title_slug}.pdf"
    elif len(pdf_files) == 1:
        details["pdf_filename"] = pdf_files[0]
    elif "paper.pdf" in filename_set:
        details["pdf_filename"] = "paper.pdf"
    elif pdf_files:
        details["pdf_filename"] = sorted(pdf_files)[0]

    # Check GitHub Pages
    pages_proc = _run_gh(gh_bin, ["api", f"repos/{github_user}/{repo_name}/pages"], check=False)
    if pages_proc.returncode == 0:
        details["pages_enabled"] = True

    return details


def _zenodo_pdf_filename(rec: dict[str, Any]) -> str | None:
    for f in rec.get("files") or []:
        key = str(f.get("key") or "")
        if key.lower().endswith(".pdf"):
            return Path(key).name
    return None


def _derive_slug_from_title(title: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(base) > 64:
        base = base[:64].rsplit("-", 1)[0].strip("-") or base[:64]
    return base or "untitled-paper"


def build_paper_entry(
    *,
    zenodo_rec: dict[str, Any] | None,
    repo: dict[str, Any] | None,
    repo_info: dict[str, Any] | None,
    canonical_domain: str,
) -> dict[str, Any]:
    """Combine matched Zenodo record and/or GitHub repository into canonical papers.json object."""
    zmeta = (zenodo_rec or {}).get("metadata") or {}
    pyaml = (repo_info or {}).get("paper_yaml") or {}
    cff = (repo_info or {}).get("citation_cff") or {}

    # Slug
    if repo and repo.get("name"):
        slug = str(repo["name"])
    elif pyaml.get("slug"):
        slug = str(pyaml["slug"])
    else:
        slug = _derive_slug_from_title(str(zmeta.get("title") or (zenodo_rec or {}).get("title") or "untitled"))

    # Title
    if zmeta.get("title"):
        title = str(zmeta["title"]).strip()
    elif cff.get("title"):
        title = str(cff["title"]).strip()
    elif pyaml.get("title"):
        base_title = str(pyaml["title"]).strip()
        subtitle = str(pyaml.get("subtitle") or "").strip()
        title = f"{base_title}: {subtitle}" if subtitle else base_title
    else:
        title = slug

    # Date (YYYY-MM-DD)
    date_candidates = [
        str(zmeta.get("publication_date") or "").strip(),
        str(pyaml.get("date_published") or "").strip(),
        str(cff.get("date-released") or "").strip(),
    ]
    date_val = ""
    for cand in date_candidates:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cand):
            date_val = cand
            break
    if not date_val:
        date_val = next((c[:10] for c in date_candidates if len(c) >= 10), "")

    # DOIs & status
    concept_doi = str((zenodo_rec or {}).get("conceptdoi") or "").strip() or None
    version_doi = str((zenodo_rec or {}).get("doi") or zmeta.get("doi") or "").strip() or None
    if not version_doi and pyaml.get("doi"):
        version_doi = str(pyaml["doi"]).strip() or None
    if not concept_doi and cff.get("doi"):
        cand_doi = str(cff["doi"]).strip()
        if cand_doi and cand_doi != version_doi:
            concept_doi = cand_doi
        elif cand_doi and not version_doi:
            version_doi = cand_doi

    has_doi = bool(concept_doi or version_doi)
    status = "published" if has_doi else "unminted"
    primary_doi = concept_doi or version_doi
    doi_url = f"https://doi.org/{primary_doi}" if primary_doi else None

    if status == "unminted":
        concept_doi = None
        version_doi = None
        doi_url = None

    # Provenance: pipeline repos always include paper.yaml (and direct PDF deposit with ORCID)
    is_pipeline = bool((repo_info or {}).get("has_paper_yaml"))
    if not is_pipeline and zenodo_rec is not None and repo is None:
        creators = zmeta.get("creators") or []
        has_orcid = any(str(c.get("orcid") or "").strip() == AUTHOR_ORCID for c in creators)
        is_pipeline = has_orcid and (_zenodo_pdf_filename(zenodo_rec) is not None)
    provenance = "pipeline" if is_pipeline else "pre-pipeline"

    # URLs
    repo_url = str(repo["url"]) if (repo and repo.get("url")) else None
    has_pages = bool(
        (repo_info or {}).get("pages_enabled")
        or (repo_info or {}).get("has_index_html")
    )
    domain_base = canonical_domain.rstrip("/")
    page_url = f"{domain_base}/{slug}/" if (repo and has_pages) else None

    pdf_filename = (repo_info or {}).get("pdf_filename") or (
        _zenodo_pdf_filename(zenodo_rec) if zenodo_rec else None
    )
    if page_url and pdf_filename:
        pdf_url: str | None = f"{domain_base}/{slug}/{pdf_filename}"
    else:
        pdf_url = None

    # Abstract (prefer clean plain-text from paper.yaml / CITATION.cff, else strip HTML from Zenodo)
    raw_abstract = (
        str(pyaml.get("abstract") or "").strip()
        or str(cff.get("abstract") or "").strip()
        or str(zmeta.get("description") or "").strip()
    )
    abstract = clean_abstract(raw_abstract)

    return {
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


def load_existing_unminted(papers_path: Path) -> list[dict[str, Any]]:
    if not papers_path.is_file():
        return []
    try:
        existing = json.loads(papers_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(existing, list):
        return []
    return [p for p in existing if isinstance(p, dict) and p.get("status") == "unminted"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bootstrap data/papers.json from Zenodo and GitHub paper repositories."
    )
    parser.add_argument(
        "--pipeline-dir",
        type=Path,
        default=DEFAULT_PIPELINE_DIR,
        help="Read-only path to theoretical-research-pipeline for convention verification",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PAPERS_JSON,
        help="Output JSON path (default: data/papers.json)",
    )
    parser.add_argument(
        "--no-preserve-unminted",
        action="store_true",
        help="Do not carry forward existing manual unminted entries from data/papers.json",
    )
    args = parser.parse_args(argv)

    print("1. Inspecting theoretical-research-pipeline conventions...")
    conventions = inspect_pipeline_conventions(args.pipeline_dir)
    orcid = conventions["author_orcid"]
    github_user = conventions["github_user"]
    if conventions["pipeline_found"]:
        print(f"   • Verified pipeline at: {args.pipeline_dir}")
    else:
        print(f"   • Pipeline directory not found at {args.pipeline_dir}; using canonical defaults.")
    print(
        f"   • Author ORCID: {orcid} | GitHub: {github_user} | "
        f"Slug: {conventions['repo_slug_pattern']} | PDF: {conventions['pdf_filename_pattern']}"
    )

    print("\n2. Querying Zenodo REST API...")
    zenodo_records, orcid_count, supplement_count = fetch_all_zenodo_records(orcid, github_user)
    print(f"   • Records from ORCID query (creators.orcid:{orcid}): {orcid_count}")
    if supplement_count:
        print(
            f"   • Additional pre-pipeline records from creator-name query "
            f'(creators.name:"{AUTHOR_ZENODO_NAME}"): {supplement_count}'
        )
    print(f"   • Total unique Zenodo records: {len(zenodo_records)}")

    print("\n3. Listing GitHub repositories via gh CLI...")
    gh_bin = find_gh()
    all_repos = list_github_repos(gh_bin, github_user)
    print(f"   • Total GitHub repositories scanned: {len(all_repos)}")

    zenodo_slugs: dict[str, str] = {}
    for rec in zenodo_records:
        slug_hint = _extract_repo_slug_from_zenodo(rec, github_user)
        if slug_hint:
            zenodo_slugs[str(rec["id"])] = slug_hint
    zenodo_slugs_lower = {s.lower() for s in zenodo_slugs.values()}

    candidate_repos = [
        repo for repo in all_repos if _is_candidate_paper_repo(repo, zenodo_slugs_lower, github_user)
    ]
    print(f"   • Candidate paper repositories found: {len(candidate_repos)}")

    repo_by_lower: dict[str, dict[str, Any]] = {str(r["name"]).lower(): r for r in candidate_repos}
    repo_infos: dict[str, dict[str, Any]] = {}
    for repo in candidate_repos:
        rname = str(repo["name"])
        repo_infos[rname] = inspect_github_repo(gh_bin, github_user, rname)

    print("\n4. Joining Zenodo records to GitHub paper repositories...")
    matched_repo_names: set[str] = set()
    matched_zenodo_ids: set[str] = set()
    papers: list[dict[str, Any]] = []

    for rec in zenodo_records:
        rec_id = str(rec.get("id") or "")
        zmeta = rec.get("metadata") or {}
        rec_dois = {
            d
            for d in (
                str(rec.get("doi") or "").strip(),
                str(rec.get("conceptdoi") or "").strip(),
                str(zmeta.get("doi") or "").strip(),
            )
            if d
        }
        rec_title_norm = _normalize_title(str(zmeta.get("title") or rec.get("title") or ""))

        matched_repo: dict[str, Any] | None = None

        # Match priority 1: Explicit repo slug in Zenodo metadata
        slug_hint = zenodo_slugs.get(rec_id)
        if slug_hint and slug_hint.lower() in repo_by_lower:
            matched_repo = repo_by_lower[slug_hint.lower()]

        # Match priority 2: Shared DOI in paper.yaml or CITATION.cff
        if matched_repo is None and rec_dois:
            for repo in candidate_repos:
                rname = str(repo["name"])
                if rname in matched_repo_names:
                    continue
                if rec_dois & set(repo_infos[rname]["dois"]):
                    matched_repo = repo
                    break

        # Match priority 3: Normalized title match
        if matched_repo is None and rec_title_norm:
            for repo in candidate_repos:
                rname = str(repo["name"])
                if rname in matched_repo_names:
                    continue
                info = repo_infos[rname]
                cand_titles = [
                    str(info["citation_cff"].get("title") or ""),
                    str(info["paper_yaml"].get("title") or ""),
                ]
                for ct in cand_titles:
                    ct_norm = _normalize_title(ct)
                    if ct_norm and (ct_norm == rec_title_norm or ct_norm in rec_title_norm or rec_title_norm in ct_norm):
                        matched_repo = repo
                        break
                if matched_repo is not None:
                    break

        if matched_repo is not None:
            rname = str(matched_repo["name"])
            matched_repo_names.add(rname)
            matched_zenodo_ids.add(rec_id)
            papers.append(
                build_paper_entry(
                    zenodo_rec=rec,
                    repo=matched_repo,
                    repo_info=repo_infos[rname],
                    canonical_domain=CANONICAL_DOMAIN,
                )
            )
        else:
            papers.append(
                build_paper_entry(
                    zenodo_rec=rec,
                    repo=None,
                    repo_info=None,
                    canonical_domain=CANONICAL_DOMAIN,
                )
            )

    unmatched_zenodo = [r for r in zenodo_records if str(r.get("id") or "") not in matched_zenodo_ids]
    unmatched_repos = [r for r in candidate_repos if str(r.get("name") or "") not in matched_repo_names]

    # Include any unmatched candidate paper repos as unminted (unless excluded)
    existing_slugs = {p["slug"] for p in papers}
    for repo in unmatched_repos:
        rname = str(repo["name"])
        entry = build_paper_entry(
            zenodo_rec=None,
            repo=repo,
            repo_info=repo_infos[rname],
            canonical_domain=CANONICAL_DOMAIN,
        )
        if entry["slug"] not in existing_slugs:
            papers.append(entry)
            existing_slugs.add(entry["slug"])

    # Preserve existing manual unminted entries
    preserved_unminted = 0
    if not args.no_preserve_unminted:
        for entry in load_existing_unminted(args.output):
            slug = str(entry.get("slug") or "")
            if slug and slug not in existing_slugs:
                papers.append(entry)
                existing_slugs.add(slug)
                preserved_unminted += 1

    # Sort deterministically: date descending, then slug ascending
    papers.sort(key=lambda item: item.get("slug") or "")
    papers.sort(key=lambda item: item.get("date") or "", reverse=True)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(papers, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Summary report
    print("\n" + "=" * 72)
    print("BOOTSTRAP SUMMARY")
    print("=" * 72)
    print(f"Output file:              {args.output}")
    print(f"Zenodo records found:     {len(zenodo_records)} (ORCID: {orcid_count}, creator-name supplement: {supplement_count})")
    print(f"Matched Zenodo <-> Repo:  {len(matched_zenodo_ids)}")
    print(f"Unmatched Zenodo records: {len(unmatched_zenodo)}")
    print(f"Unmatched paper repos:    {len(unmatched_repos)}")
    if preserved_unminted:
        print(f"Preserved manual entries: {preserved_unminted}")
    print(f"Total entries written:    {len(papers)}")
    print("-" * 72)
    for idx, p in enumerate(papers, start=1):
        doi_label = p["concept_doi"] or p["version_doi"] or "unminted"
        pdf_name = Path(p["pdf_url"]).name if p["pdf_url"] else "(none)"
        print(
            f"  {idx}. [{p['date']}] {p['slug']}\n"
            f"     Title:      {p['title']}\n"
            f"     Status:     {p['status']} ({p['provenance']}) | DOI: {doi_label}\n"
            f"     PDF:        {pdf_name}"
        )
    if unmatched_zenodo:
        print("-" * 72)
        print("Unmatched Zenodo records:")
        for rec in unmatched_zenodo:
            print(f"  - id={rec.get('id')} doi={rec.get('doi')} title={rec.get('title')}")
    if unmatched_repos:
        print("-" * 72)
        print("Unmatched candidate GitHub repos:")
        for repo in unmatched_repos:
            print(f"  - {repo.get('name')} ({repo.get('url')})")
    print("-" * 72)
    print(
        "To manually add pre-pipeline unminted works, see data/README.md and "
        "data/unminted.example.json, then run: python3 scripts/build.py"
    )
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
