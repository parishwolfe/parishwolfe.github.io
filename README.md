# Parish Wolfe — Research Hub

Data-driven, zero-framework static research hub hosted via GitHub Pages at `https://parishwolfe.github.io/` (configured for canonical root domain `https://parishwolfe.com/`).

## Structure

- `data/papers.json` — Canonical catalog of published and unminted works (sorted by `date` descending). See [`data/README.md`](./data/README.md) for the schema and instructions for manually adding unminted pre-pipeline entries.
- `scripts/bootstrap.py` — One-shot discovery script that inspects `theoretical-research-pipeline` conventions, queries Zenodo and GitHub, joins matching records, and writes `data/papers.json`.
- `scripts/build.py` — Pure-stdlib static site generator producing `index.html`, `sitemap.xml`, and `papers.bib` at the repository root.
- `scripts/upsert.py` — Idempotent upsert utility keyed by `slug` for merging new or updated paper metadata into `data/papers.json`.
- `.github/workflows/register-paper.yml` — Automated hook triggered via `repository_dispatch` (`paper_published`) or `workflow_dispatch` to upsert a paper, rebuild the hub, and push back to `main`.

## Usage

```bash
# Re-discover papers from Zenodo and GitHub (preserves manual unminted entries)
python3 scripts/bootstrap.py

# Regenerate index.html, sitemap.xml, and papers.bib from data/papers.json
python3 scripts/build.py

# Upsert a single paper entry from JSON and rebuild
python3 scripts/upsert.py --payload-file path/to/paper.json
python3 scripts/build.py
```

## Subpath Safety

GitHub Pages serves project sites (such as `parishwolfe/*-paper`) under `<root-domain>/<repo-name>/`. Do not add top-level directories to this repository that match any paper repository name.
