"""maigret-triage: score Maigret username-search hits by whether they are worth manual review.

Maigret reports many "claimed" profiles; a large share are false positives (soft 404s, redirects to a
home or login page, search pages that echo the username). This script fetches each claimed profile URL,
extracts a few signals from the response, and ranks the hits so a human reviews the promising ones first.

Usage:
    python triage.py report_<username>_simple.json [-o out_prefix] [--workers 4] [--delay 1.0]
Writes <out_prefix>.csv and <out_prefix>.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import requests

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
TIMEOUT = 15

# Phrases that usually mean "this profile does not exist", even when the server answers 200.
NOT_FOUND_PHRASES = [
    "page not found", "user not found", "profile not found", "this page isn't available",
    "this account doesn't exist", "sorry, this page", "no such user", "doesn't exist",
    "account suspended", "has been suspended", "404", "не найден", "не знайдено", "страница не найдена",
]
LOGIN_PHRASES = ["log in to continue", "sign in to continue", "please log in", "login required", "войдите"]


@dataclass
class Hit:
    site: str
    url: str
    tags: list[str] = field(default_factory=list)


@dataclass
class Result:
    site: str
    url: str
    final_url: str = ""
    http_status: int | None = None
    title: str = ""
    text_len: int = 0
    username_in_title: bool = False
    username_in_text: bool = False
    not_found_phrase: str = ""
    login_wall: bool = False
    redirected_off_profile: bool = False
    external_links: int = 0
    has_og_image: bool = False
    error: str = ""
    score: int = 0
    verdict: str = ""
    reasons: str = ""


def load_hits(path: Path) -> list[Hit]:
    """Read a Maigret JSON report (simple JSON or NDJSON) and return claimed profiles only."""
    raw = path.read_text(encoding="utf-8").strip()
    records: list[tuple[str, dict]] = []
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            records = list(data.items())
        elif isinstance(data, list):
            records = [(r.get("sitename") or r.get("site_name") or "", r) for r in data]
    except json.JSONDecodeError:
        for line in raw.splitlines():
            if line.strip():
                r = json.loads(line)
                records.append((r.get("sitename") or r.get("site_name") or "", r))

    hits = []
    for site, rec in records:
        status = rec.get("status")
        state = status.get("status") if isinstance(status, dict) else status
        if state is not None and str(state).lower() != "claimed":
            continue
        url = rec.get("url_user") or (status.get("url") if isinstance(status, dict) else None)
        if not url:
            continue
        tags = (status.get("tags") if isinstance(status, dict) else None) or rec.get("tags") or []
        name = site or (status.get("site_name") if isinstance(status, dict) else "") or urlparse(url).netloc
        hits.append(Hit(site=name, url=url, tags=list(tags)))
    return hits


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self._in_title = False
        self._skip = 0
        self.text: list[str] = []
        self.links: list[str] = []
        self.og_image = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "a" and a.get("href", "").startswith("http"):
            self.links.append(a["href"])
        elif tag == "meta" and a.get("property") == "og:image" and a.get("content"):
            self.og_image = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.text.append(data)


def analyse(hit: Hit, username: str, status: int | None, final_url: str, html: str) -> Result:
    """Extract signals from a fetched page. Pure function: no network, easy to test."""
    p = _PageParser()
    p.feed(html)
    text = re.sub(r"\s+", " ", " ".join(p.text)).strip()
    low_text, low_title, user = text.lower(), p.title.lower(), username.lower()
    host = urlparse(hit.url).netloc

    r = Result(site=hit.site, url=hit.url, final_url=final_url, http_status=status, title=p.title.strip()[:120])
    r.text_len = len(text)
    r.username_in_title = user in low_title
    r.username_in_text = user in low_text
    r.not_found_phrase = next((ph for ph in NOT_FOUND_PHRASES if ph in low_title or ph in low_text[:2000]), "")
    r.login_wall = any(ph in low_text[:3000] for ph in LOGIN_PHRASES)
    r.redirected_off_profile = bool(final_url) and user not in final_url.lower() and urlparse(final_url).path in ("", "/", "/login", "/signin")
    r.external_links = sum(1 for link in p.links if urlparse(link).netloc not in ("", host))
    r.has_og_image = p.og_image
    score(r)
    return r


def score(r: Result) -> None:
    """Additive score 0–100. Weights are deliberately simple; tune them on your own labelled results."""
    s, why = 50, []
    if r.http_status is None or r.error:
        s, why = 0, ["fetch failed"]
    else:
        if r.http_status >= 400:
            s -= 40; why.append(f"HTTP {r.http_status}")
        if r.redirected_off_profile:
            s -= 30; why.append("redirected away from profile")
        if r.not_found_phrase:
            s -= 30; why.append(f"'{r.not_found_phrase}' on page")
        if r.login_wall:
            s -= 10; why.append("login wall")
        if r.username_in_title:
            s += 20; why.append("username in title")
        elif r.username_in_text:
            s += 10; why.append("username in text")
        else:
            s -= 15; why.append("username absent")
        if r.text_len < 200:
            s -= 10; why.append("almost empty page")
        if r.external_links >= 3:
            s += 10; why.append(f"{r.external_links} external links")
        if r.has_og_image:
            s += 5; why.append("og:image")
    r.score = max(0, min(100, s))
    r.verdict = "review" if r.score >= 65 else "maybe" if r.score >= 40 else "noise"
    r.reasons = "; ".join(why)


def fetch(hit: Hit, username: str, session: requests.Session, delay: float) -> Result:
    time.sleep(delay)
    try:
        resp = session.get(hit.url, timeout=TIMEOUT, allow_redirects=True)
        ctype = resp.headers.get("content-type", "")
        html = resp.text if "html" in ctype or not ctype else ""
        return analyse(hit, username, resp.status_code, resp.url, html)
    except requests.RequestException as exc:
        r = Result(site=hit.site, url=hit.url, error=type(exc).__name__)
        score(r)
        return r


def guess_username(path: Path) -> str:
    m = re.search(r"report_(.+?)(?:_simple|_ndjson)?\.json$", path.name)
    return m.group(1) if m else ""


def write_outputs(results: list[Result], prefix: Path, username: str) -> None:
    results.sort(key=lambda r: r.score, reverse=True)
    with open(prefix.with_suffix(".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(results[0]).keys()))
        w.writeheader()
        w.writerows(asdict(r) for r in results)
    counts = {v: sum(r.verdict == v for r in results) for v in ("review", "maybe", "noise")}
    lines = [f"# Maigret triage — `{username}`", "",
             f"{len(results)} claimed profiles: **{counts['review']} review**, {counts['maybe']} maybe, {counts['noise']} noise.", "",
             "Scores are heuristics, not findings. Every 'review' hit still needs manual verification.", "",
             "| Score | Verdict | Site | URL | Reasons |", "|---|---|---|---|---|"]
    lines += [f"| {r.score} | {r.verdict} | {r.site} | {r.url} | {r.reasons} |" for r in results]
    prefix.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("report", type=Path, help="Maigret JSON report (simple JSON or NDJSON)")
    ap.add_argument("-u", "--username", help="username searched (default: taken from report filename)")
    ap.add_argument("-o", "--out", type=Path, help="output prefix (default: triage_<username>)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=1.0, help="seconds to wait before each request")
    a = ap.parse_args(argv)

    username = a.username or guess_username(a.report)
    if not username:
        ap.error("could not infer username from filename; pass --username")
    hits = load_hits(a.report)
    if not hits:
        print("No claimed profiles in report.", file=sys.stderr)
        return 1
    print(f"{len(hits)} claimed profiles for '{username}'; fetching with {a.workers} workers...", file=sys.stderr)

    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        results = list(pool.map(lambda h: fetch(h, username, session, a.delay), hits))

    prefix = a.out or Path(f"triage_{username}")
    write_outputs(results, prefix, username)
    print(f"Wrote {prefix.with_suffix('.csv')} and {prefix.with_suffix('.md')}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
