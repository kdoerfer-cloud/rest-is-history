#!/usr/bin/env python3
"""
Private, ad-free podcast feeds of The Rest Is History in historical order.

For a nation (or later an era), takes the site's episodes in Journeys order (field "jx"),
keeps the ones not yet heard (data/listened.json), and points each at the matching episode
in Karl's Rest Is History Club feed (ad-free audio). Writes one RSS file per feed.

The Club feed address and every Club audio link carry Karl's subscriber key, so:
  * the output NEVER goes into this public repository: it is written under .claude/feeds/
    (ignored) and, with --upload, to a secret gist;
  * nothing here prints an address.
The Club feed address is read at run time from Karl's Overcast export (Chrome sign-in),
as scripts/overcast_state.py does.

Dates are made up: episode 1 of the feed gets the oldest date, so "oldest first" plays
history in order. The feed is marked serial, which podcast apps show oldest first.

Usage: python3 scripts/history_feeds.py --nation Ireland [--unheard-only] [--upload]
Expected size: a feed of 5 to 60 episodes; a few seconds (two downloads).
"""
import argparse, json, re, ssl, sys, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import overcast_state as oc

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".claude" / "feeds"
ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def _get(url, cookie=None):
    h = {"User-Agent": "rih-feeds/1"}
    if cookie:
        h["Cookie"] = "o=" + cookie
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60, context=_ctx()).read()


def club_items():
    """[{title, url, type, length, dur, desc}] from the Club feed. Never prints the address."""
    c = oc._cookie()
    if not c:
        sys.exit("No Overcast sign-in found in Chrome.")
    opml = ET.fromstring(_get(oc.EXPORT, c))
    feed = next((o.get("xmlUrl") for o in opml.iter("outline")
                 if o.get("type") == "rss" and "rest is history club" in (o.get("title") or "").lower()), None)
    if not feed:
        sys.exit("The Club feed is not in the Overcast account.")
    rss = ET.fromstring(_get(feed))
    items = []
    for it in rss.iter("item"):
        enc = it.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        items.append({"title": it.findtext("title") or "", "url": enc.get("url"),
                      "type": enc.get("type") or "audio/mpeg", "length": enc.get("length") or "0",
                      "dur": it.findtext(f"{{{ITUNES}}}duration") or ""})
    return items


def build(nation, include_heard=False):
    eps = json.loads((ROOT / "data/episodes.json").read_text())["episodes"]
    heard = set(json.loads((ROOT / "data/listened.json").read_text()).get("listened", {}))
    pick = [e for e in eps if nation in (e.get("c") or []) and e.get("jk") != "x"
            and (include_heard or e["k"] not in heard)]
    pick.sort(key=lambda e: e["jx"])
    items = club_items()
    matched, unmatched = oc.match_overcast(items, eps)
    by_key = {}
    for keys, it in matched:
        for k in keys:
            by_key.setdefault(k, it)
    rows, missing, seen = [], [], set()
    for e in pick:
        it = by_key.get(e["k"])
        if not it:
            missing.append(e["t"]); continue
        if it["url"] in seen:                     # Club merges some public parts into one episode
            continue
        seen.add(it["url"]); rows.append((e, it))
    return rows, missing, len(items), len(unmatched)


def rss(nation, rows):
    base = datetime(2000, 1, 1, 12, tzinfo=timezone.utc)
    slug = re.sub(r"[^a-z0-9]+", "-", nation.lower()).strip("-")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<rss version="2.0" xmlns:itunes="{ITUNES}">', "<channel>",
           f"<title>{escape('History in order: ' + nation)}</title>",
           "<link>https://kdoerfer-cloud.github.io/rest-is-history/</link>",
           f"<description>{escape('The Rest Is History episodes about ' + nation + ', in historical order. Private feed.')}</description>",
           "<language>en</language>", "<itunes:type>serial</itunes:type>",
           "<itunes:block>Yes</itunes:block>"]
    for i, (e, it) in enumerate(rows, 1):
        when = format_datetime(base + timedelta(days=i))
        yr = lambda y: f"{-y} BC" if y < 0 else str(y)
        yrs = yr(e["y0"]) if e["y0"] == e["y1"] else f"{yr(e['y0'])} to {yr(e['y1'])}"
        out += ["<item>",
                f"<title>{escape(f'{i:02d}. ' + e['t'])}</title>",
                f'<guid isPermaLink="false">rih-hist-{slug}-{e["k"]}</guid>',
                f"<pubDate>{when}</pubDate>",
                f'<enclosure url="{escape(it["url"])}" type="{escape(it["type"])}" length="{escape(it["length"])}"/>',
                f"<itunes:episode>{i}</itunes:episode>",
                f"<itunes:duration>{escape(it['dur'])}</itunes:duration>" if it["dur"] else "",
                f"<description>{escape('Years ' + yrs + '. ' + (e.get('desc') or ''))}</description>",
                "</item>"]
    out += ["</channel>", "</rss>"]
    return slug, "\n".join(x for x in out if x)


GISTS = OUT / "gists.json"   # slug -> {"id", "nation", "unheard_only"}; local, git-ignored


def _gist_key():
    import subprocess
    r = subprocess.run(["security", "find-generic-password", "-s", "rih-gist", "-w"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("No Keychain item 'rih-gist'. Save the gist key first.")
    return r.stdout.strip()


def _feeds():
    ids = json.loads(GISTS.read_text()) if GISTS.exists() else {}
    return {k: (v if isinstance(v, dict) else {"id": v}) for k, v in ids.items()}


def upload(slug, text, nation, unheard_only=False):
    """Create or update a SECRET gist holding the feed. Returns the raw URL. Never prints the key."""
    ids = _feeds()
    fname = f"history-{slug}.xml"
    body = {"files": {fname: {"content": text}}}
    gid = ids.get(slug, {}).get("id")
    if gid:
        url, method = f"https://api.github.com/gists/{gid}", "PATCH"
    else:
        url, method = "https://api.github.com/gists", "POST"
        body.update(public=False, description="History in order (private feed)")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method=method, headers={
        "Authorization": f"Bearer {_gist_key()}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "rih-history-feeds"})
    with urllib.request.urlopen(req, context=_ctx(), timeout=60) as r:
        g = json.load(r)
    if g.get("public"):
        sys.exit("Gist came back PUBLIC; stopping. Delete it on GitHub.")
    ids[slug] = {"id": g["id"], "nation": nation, "unheard_only": unheard_only}
    GISTS.write_text(json.dumps(ids, indent=1))
    owner = g["owner"]["login"]
    return f"https://gist.githubusercontent.com/{owner}/{g['id']}/raw/{fname}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nation")
    ap.add_argument("--refresh", action="store_true",
                    help="rebuild and re-upload every feed already uploaded (nightly sync)")
    ap.add_argument("--unheard-only", action="store_true",
                    help="leave out episodes already heard (default: include everything)")
    ap.add_argument("--upload", action="store_true", help="put the feed in a secret gist")
    a = ap.parse_args()
    if a.refresh:
        return refresh()
    if not a.nation:
        ap.error("--nation is required unless --refresh")
    rows, missing, n_club, n_unmatched = build(a.nation, not a.unheard_only)
    slug, text = rss(a.nation, rows)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{slug}.xml").write_text(text)
    print(f"Club feed: {n_club} episodes ({n_unmatched} not matched to the site).")
    print(f"{a.nation}: {len(rows)} episodes in the feed, {len(missing)} with no Club episode.")
    for i, (e, _) in enumerate(rows, 1):
        print(f"  {i:2d}. {e['y0']:>6} {e['t']}")
    for t in missing:
        print(f"  missing: {t}")
    if a.upload:
        print(f"Uploaded. Add this address in Overcast: {upload(slug, text, a.nation, a.unheard_only)}")
    else:
        print(f"Written: .claude/feeds/{slug}.xml (private; not uploaded)")


def refresh():
    """Rebuild each uploaded feed; upload only when its content changed. Prints no addresses."""
    feeds = _feeds()
    if not feeds:
        print("History feeds: none uploaded yet.")
        return
    for slug, f in feeds.items():
        nation = f.get("nation") or slug.replace("-", " ").title()
        try:
            rows, missing, _, _ = build(nation, not f.get("unheard_only"))
            _, text = rss(nation, rows)
            path = OUT / f"{slug}.xml"
            if path.exists() and path.read_text() == text:
                print(f"History feed {nation}: unchanged ({len(rows)} episodes).")
                continue
            upload(slug, text, nation, bool(f.get("unheard_only")))
            path.write_text(text)
            print(f"History feed {nation}: uploaded ({len(rows)} episodes, {len(missing)} with no Club episode).")
        except Exception as ex:  # keep going; one feed failing must not stop the rest
            print(f"History feed {nation}: FAILED ({type(ex).__name__}: {ex})")


if __name__ == "__main__":
    main()
