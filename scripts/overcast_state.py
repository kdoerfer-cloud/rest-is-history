#!/usr/bin/env python3
"""
Read Karl's Overcast play state for The Rest Is History, using Chrome's existing sign-in.

Overcast has no API. Its website offers an "All data" export (OPML) that lists, for every
episode you have touched, whether it is played and how far in you are. This module downloads
that file with the overcast.fm login cookie Chrome already holds, so no password is needed:

  * the cookie is read from Chrome's own cookie store at run time and never printed or saved;
  * Chrome encrypts cookies with a key in the macOS keychain ("Chrome Safe Storage"), so the
    first run makes macOS ask whether to allow it (click "Always Allow");
  * when the sign-in expires (Chrome showed Dec 2027) or anything else fails, read_overcast()
    returns None and the caller carries on with Apple's data alone.

    python3 scripts/overcast_state.py      # print counts only, as a check

Club titles differ a little from the public feed ("Ep 2" for "Part 2", a dropped part number,
"29 Dec" for "12 Days"), so match_overcast() tries looser forms only when they are unambiguous.
"""
import hashlib, re, shutil, sqlite3, subprocess, sys, tempfile, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

CHROME = Path.home() / "Library/Application Support/Google/Chrome"
EXPORT = "https://overcast.fm/account/export_opml/extended"
SHOW = "rest is history"            # podcast titles containing this (the Club feed, the public one)
# Club titles that no rule can tie to the public feed; checked by hand 2026-12-12.
ALIASES = {"charlemagne pagan hunter p2": ["n524"],          # public: "Pagan Killer (Part 2)"
           "crossing the rubicon": ["n134", "n135"],          # Club merges the two public parts
           # Club titles that differ from the public ones (checked 2026-12-15: lengths agree,
           # Club 3-9 min shorter as adverts are cut)
           "lee miller uncovering the horrors of world war two": ["n493"],
           "the charge of the light brigade the siege of sebastopol p3": ["n723"],
           "stalingrad pavlovs house and the red army p2": ["n215"],
           "the first world war death in the trenches p1": ["n671"],
           "the nazis in power the war on the jews p6": ["n409"],
           "the french revolution liberty equality fraternity p6": ["n480"]}


def _norm(t):
    t = str(t or "").lower().replace("&", "and")
    t = re.sub(r"[’'\"“”]", "", t)
    t = re.sub(r"^\s*\d+[.:]\s*", "", t)                       # "380. Captain Cook" -> "captain cook"
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _n2(t):                                                    # Part/Ep/Episode N alike; 12 Days = "29 Dec"
    t = re.sub(r"\b(part|ep|episode)\s*(\d+)\b", r"p\2", _norm(t))     # also "Ep2"
    t = re.sub(r"\bjr\b\s*", "", t)                                # "Martin Luther King Jr."
    return re.sub(r"^(12 days|\d{1,2} dec)\s+", "", t).strip()


def _n3(t):                                                    # part number dropped
    return re.sub(r"\s*p\d+$", "", _n2(t))


def _cookie():
    """Overcast's login cookie from Chrome, decrypted in memory. None if absent."""
    db = None
    for cand in [CHROME / "Default/Cookies", *sorted(CHROME.glob("Profile */Cookies"))]:
        if cand.exists():
            tmp = Path(tempfile.gettempdir()) / "rih-chrome-cookies.sqlite"
            shutil.copy2(cand, tmp)
            con = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
            row = con.execute("SELECT encrypted_value FROM cookies WHERE host_key LIKE '%overcast.fm' "
                              "AND name='o' ORDER BY expires_utc DESC LIMIT 1").fetchone()
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
            con.close()
            tmp.unlink(missing_ok=True)
            if row:
                db = (row[0], int(meta.get("version", 0)))
                break
    if not db:
        return None
    enc, version = db
    pw = subprocess.run(["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage"],
                        capture_output=True, text=True, timeout=60)
    if pw.returncode != 0 or not pw.stdout.strip():
        raise RuntimeError("keychain refused 'Chrome Safe Storage' (allow it when macOS asks)")
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key = hashlib.pbkdf2_hmac("sha1", pw.stdout.strip().encode(), b"saltysalt", 1003, 16)
    if enc[:3] != b"v10":
        raise RuntimeError("unknown Chrome cookie format")
    dec = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    raw = dec.update(enc[3:]) + dec.finalize()
    raw = raw[:-raw[-1]]                                       # PKCS#7 padding
    if version >= 24:                                          # newer Chrome: SHA-256 of the domain first
        raw = raw[32:]
    return raw.decode()


def read_overcast():
    """[{title, played, progress, when_ms}] for Rest Is History episodes, or None if unavailable."""
    try:
        c = _cookie()
        if not c:
            print("Overcast: no sign-in found in Chrome; using Apple only.")
            return None
        req = urllib.request.Request(EXPORT, headers={"Cookie": "o=" + c, "User-Agent": "rih-sync/1"})
        try:                                                   # python.org builds lack system certificates
            import certifi, ssl
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = None
        body = urllib.request.urlopen(req, timeout=60, context=ctx).read()
        root = ET.fromstring(body)
    except Exception as err:                                   # never fail the whole sync over Overcast
        print(f"Overcast: skipped ({type(err).__name__}: {err}); using Apple only.")
        return None
    feeds = [o for o in root.iter("outline") if o.get("type") == "rss"]
    if not feeds:
        print("Overcast: export had no podcasts (signed out?); using Apple only.")
        return None
    out = []
    for f in feeds:
        if SHOW not in (f.get("title") or "").lower():
            continue
        for e in f.iter("outline"):
            if e.get("type") != "podcast-episode":
                continue
            when = 0
            if e.get("userUpdatedDate"):
                try:
                    when = int(parsedate_to_datetime(e.get("userUpdatedDate")).timestamp() * 1000)
                except Exception:
                    pass
            out.append({"title": e.get("title") or "", "played": e.get("played") == "1",
                        "progress": int(e.get("progress") or 0), "when": when})
    return out


def match_overcast(rows, episodes):
    """Attach site episode keys to Overcast rows. Returns (matched [(keys, row)], unmatched titles)."""
    idx = []
    for f in (_norm, _n2, _n3):
        m = {}
        for e in episodes:
            for t in {e.get("t"), e.get("ft")}:
                if t:
                    m.setdefault(f(t), set()).add(e["k"])
        idx.append((f, m))
    matched, unmatched = [], []
    for r in rows:
        keys = ALIASES.get(_n2(r["title"]))
        if not keys:
            for f, m in idx:
                hit = m.get(f(r["title"]))
                if hit and len(hit) == 1:
                    keys = list(hit)
                    break
        (matched.append((keys, r)) if keys else unmatched.append(r["title"]))
    return matched, unmatched


if __name__ == "__main__":
    import json
    rows = read_overcast()
    if rows is None:
        sys.exit(1)
    root = Path(__file__).resolve().parent.parent
    eps = json.loads((root / "data/episodes.json").read_text())["episodes"]
    m, u = match_overcast(rows, eps)
    print(f"Overcast rows {len(rows)}: played {sum(r['played'] for r in rows)}, "
          f"with a position {sum(1 for r in rows if r['progress'] and not r['played'])}; "
          f"matched {len(m)}, unmatched {len(u)}")
