import json
from pathlib import Path

from triage import Hit, analyse, guess_username, load_hits

USER = "jdoe_osint"


def test_load_simple_json_keeps_only_claimed(tmp_path: Path):
    report = {
        "GitHub": {"url_user": "https://github.com/jdoe_osint", "status": {"status": "Claimed", "tags": ["coding"]}},
        "Reddit": {"url_user": "https://reddit.com/user/jdoe_osint", "status": {"status": "Available"}},
    }
    p = tmp_path / "report_jdoe_osint_simple.json"
    p.write_text(json.dumps(report), encoding="utf-8")
    hits = load_hits(p)
    assert [h.site for h in hits] == ["GitHub"]
    assert hits[0].tags == ["coding"]


def test_load_ndjson(tmp_path: Path):
    lines = [
        {"sitename": "Keybase", "url_user": "https://keybase.io/jdoe_osint", "status": "Claimed"},
        {"sitename": "Steam", "url_user": "https://steamcommunity.com/id/jdoe_osint", "status": "Unknown"},
    ]
    p = tmp_path / "report_jdoe_osint_ndjson.json"
    p.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    assert [h.site for h in load_hits(p)] == ["Keybase"]


def test_guess_username():
    assert guess_username(Path("report_jdoe_osint_simple.json")) == USER


def test_real_profile_scores_review():
    html = f"""<html><head><title>{USER} (Jane Doe) · GitHub</title>
    <meta property="og:image" content="https://x/avatar.png"></head><body>
    <p>Jane Doe. Open-source researcher. {'Repositories and activity. ' * 20}</p>
    <a href="https://twitter.com/{USER}">t</a><a href="https://mastodon.social/@{USER}">m</a>
    <a href="https://example.org">site</a></body></html>"""
    r = analyse(Hit("GitHub", f"https://github.com/{USER}"), USER, 200, f"https://github.com/{USER}", html)
    assert r.verdict == "review", r.reasons


def test_soft_404_scores_noise():
    html = "<html><head><title>Page not found</title></head><body>Sorry, this page isn't available.</body></html>"
    r = analyse(Hit("Example", f"https://example.com/u/{USER}"), USER, 200, f"https://example.com/u/{USER}", html)
    assert r.verdict == "noise", r.reasons


def test_redirect_to_home_scores_noise():
    html = "<html><head><title>Welcome to Example</title></head><body>" + "Join now. " * 50 + "</body></html>"
    r = analyse(Hit("Example", f"https://example.com/{USER}"), USER, 200, "https://example.com/", html)
    assert r.redirected_off_profile
    assert r.verdict == "noise", r.reasons
