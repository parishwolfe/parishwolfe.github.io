# `data/papers.json` Schema & Manual Entry Guide

`data/papers.json` is the single source of truth for the research hub at `https://parishwolfe.com/`. It is an array of paper objects sorted by `date` descending (with `slug` ascending as a tie-breaker).

## Schema

| Field | Type | Description |
| --- | --- | --- |
| `slug` | `string` | Exact GitHub repository name (case-sensitive, e.g. `agnostic-vitalism-paper` or `derivative-Information-paper`) or unique URL-safe identifier for manual entries. |
| `title` | `string` | Full title of the work. |
| `date` | `string` | ISO date `YYYY-MM-DD`. |
| `status` | `"published" \| "unminted"` | `"published"` if the work has a Zenodo DOI; `"unminted"` if no DOI has been minted. |
| `provenance` | `"pipeline" \| "pre-pipeline"` | `"pipeline"` for works published via `theoretical-research-pipeline`; `"pre-pipeline"` for earlier works. |
| `concept_doi` | `string \| null` | Zenodo concept DOI (`10.5281/zenodo.XXXXXXX`), or `null` when unminted. |
| `version_doi` | `string \| null` | Zenodo version DOI (`10.5281/zenodo.YYYYYYY`), or `null` when unminted. |
| `doi_url` | `string \| null` | Canonical DOI URL (`https://doi.org/<concept_doi>`), or `null` when unminted. |
| `page_url` | `string \| null` | Canonical reading page URL (`https://parishwolfe.com/<slug>/`), or `null` if none. |
| `pdf_url` | `string \| null` | Direct PDF URL (`https://parishwolfe.com/<slug>/<Title_Slug>.pdf`), or `null` if none. |
| `repo_url` | `string \| null` | Source GitHub repository URL (`https://github.com/parishwolfe/<slug>`), or `null` if none. |
| `abstract` | `string` | Plain-text abstract (no raw HTML). |
| `note` | `string` *(optional)* | Optional archival note or disclaimer rendered beneath the abstract (omitted when absent). |

## Manually Adding an Unminted Pre-Pipeline Work

To list an earlier work that does not have a Zenodo DOI, append an object following [`unminted.example.json`](./unminted.example.json) to `data/papers.json` (or pass it to `scripts/upsert.py`), then rebuild:

```jsonc
// Paste into data/papers.json (remove comment lines before saving):
{
  "slug": "earlier-work-slug",              // unique key; must not match a top-level folder in this repo
  "title": "Title of Earlier Work",
  "date": "2025-06-15",                     // YYYY-MM-DD
  "status": "unminted",                     // no Zenodo DOI minted
  "provenance": "pre-pipeline",             // predates theoretical-research-pipeline
  "concept_doi": null,                      // must be null when unminted
  "version_doi": null,                      // must be null when unminted
  "doi_url": null,                          // must be null when unminted
  "page_url": "https://parishwolfe.com/earlier-work-slug/", // or null if no web page
  "pdf_url": "https://parishwolfe.com/earlier-work-slug/Earlier_Work.pdf", // or null if no PDF
  "repo_url": "https://github.com/parishwolfe/earlier-work-slug",          // or null if no repo
  "abstract": "Concise plain-text summary of the work."
}
```

Then regenerate `index.html`, `sitemap.xml`, and `papers.bib`:

```bash
python3 scripts/build.py
```

Alternatively, merge via CLI without editing JSON by hand:

```bash
python3 scripts/upsert.py \
  --slug earlier-work-slug \
  --title "Title of Earlier Work" \
  --date 2025-06-15 \
  --status unminted \
  --provenance pre-pipeline \
  --abstract "Concise plain-text summary of the work."
python3 scripts/build.py
```

Re-running `scripts/bootstrap.py` preserves existing manual `unminted` entries in `data/papers.json` unless `--no-preserve-unminted` is passed.
