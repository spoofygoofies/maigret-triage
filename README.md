# maigret-triage

Ranks [Maigret](https://github.com/soxoj/maigret) username-search hits by whether they are worth manual review.

Maigret checks thousands of sites and reports many profiles as "claimed". A large share are false positives: soft 404 pages that return HTTP 200, redirects to a home or login page, search pages that simply echo the username. Reviewing them one by one wastes time. This script fetches each claimed profile, extracts a few signals, and sorts the hits into **review / maybe / noise** with the reasons spelled out.

## Usage

```bash
pip install -r requirements.txt
maigret jdoe_osint --json simple          # produces report_jdoe_osint_simple.json
python triage.py report_jdoe_osint_simple.json
```

Outputs `triage_jdoe_osint.csv` (all signals) and `triage_jdoe_osint.md` (ranked table). Options: `--username`, `--out`, `--workers` (default 4), `--delay` seconds before each request (default 1.0).

## Signals and scoring

Start at 50, then:

| Signal | Effect |
|---|---|
| HTTP status >= 400 | −40 |
| Redirected to `/`, `/login` or a URL without the username | −30 |
| "Not found" phrase in title or top of page (EN/RU/UK) | −30 |
| Login wall | −10 |
| Username in page title / only in text / absent | +20 / +10 / −15 |
| Almost empty page (< 200 characters of text) | −10 |
| 3+ links to other domains | +10 |
| `og:image` present | +5 |

>= 65 → review, 40–64 → maybe, < 40 → noise. The weights are deliberately simple; adjust them after labelling a few of your own reports.

## Limitations

- A score is a triage aid, not a finding. A "review" hit only means the page looks like a real profile containing the username; whether it belongs to the person you are researching needs separate verification.
- Sites that render profiles with JavaScript return little HTML and tend to score low.
- Phrase lists are short and can misfire (for example, a real page mentioning "404").
- Same username ≠ same person.

## Responsible use

For legitimate research only: due diligence, verification, authorised investigations. The script makes one ordinary GET request per claimed profile with an identifying User-Agent and a delay between requests. It does not log in, bypass access controls or collect anything beyond the public page. Profiles of private individuals are personal data — handle results accordingly (e.g. GDPR).

## Tests

```bash
pip install pytest
pytest -q
```

## Provenance

Rewritten in October 2026 after the original script was lost; developed with AI assistance.
