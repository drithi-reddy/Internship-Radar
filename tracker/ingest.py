import logging
import time

from . import filters
from .models import SEP

log = logging.getLogger(__name__)
NO_CLOSE_PREFIXES = ("adzuna:",)   # search results rotate; absence != taken down


def ingest(conn, listings, ok_scopes, cfg, now=None):
    """Upsert fetched listings, close vanished ones, record search matches.

    Returns dict of stats. Brand-new scopes are seeded silently (matches marked notified)
    so adding a company or running for the first time doesn't fire hundreds of alerts.
    """
    now = now or time.time()
    collect = cfg.get("collect", {})
    searches = cfg.get("searches", [])
    initialized = {r["scope"] for r in conn.execute("SELECT scope FROM scopes")}
    stats = {"new": 0, "reopened": 0, "closed": 0, "matched": 0}
    seen = set()

    for l in listings:
        if not filters.passes_collect(l, collect):
            continue
        seen.add(l.uid)
        row = conn.execute("SELECT closed_at FROM listings WHERE uid=?", (l.uid,)).fetchone()
        if row is not None:
            if row["closed_at"] is not None:
                conn.execute("UPDATE listings SET closed_at=NULL WHERE uid=?", (l.uid,))
                stats["reopened"] += 1
            continue

        conn.execute(
            "INSERT INTO listings(uid,scope,source,company,title,url,locations,description,"
            "posted_ts,first_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (l.uid, l.scope, l.source, l.company, l.title, l.url, SEP.join(l.locations),
             l.description, l.posted_ts, now))
        stats["new"] += 1
        silent = l.scope not in initialized
        for s in filters.matching_searches(l, searches, now, cfg.get("_lists")):
            notified = 1 if (silent or not s.get("notify", True)) else 0
            conn.execute("INSERT OR IGNORE INTO matches(uid,search,notified) VALUES (?,?,?)",
                         (l.uid, s["name"], notified))
            stats["matched"] += 1

    # Close listings that disappeared, but only inside scopes we fetched completely.
    for scope in ok_scopes:
        if scope.startswith(NO_CLOSE_PREFIXES):
            conn.execute("INSERT OR IGNORE INTO scopes(scope, initialized_at) VALUES (?,?)", (scope, now))
            continue
        rows = conn.execute("SELECT uid FROM listings WHERE scope=? AND closed_at IS NULL",
                            (scope,)).fetchall()
        gone = [r["uid"] for r in rows if r["uid"] not in seen]
        for uid in gone:
            conn.execute("UPDATE listings SET closed_at=? WHERE uid=?", (now, uid))
        stats["closed"] += len(gone)
        conn.execute("INSERT OR IGNORE INTO scopes(scope, initialized_at) VALUES (?,?)", (scope, now))

    conn.commit()
    return stats


def rematch(conn, cfg, now=None):
    """Re-evaluate every stored open listing against the current searches (silent)."""
    from .models import Listing
    searches = cfg.get("searches", [])
    names = [s["name"] for s in searches]
    if names:
        marks = ",".join("?" * len(names))
        conn.execute(f"DELETE FROM matches WHERE search NOT IN ({marks})", names)
    else:
        conn.execute("DELETE FROM matches")
    n = 0
    for r in conn.execute("SELECT * FROM listings WHERE closed_at IS NULL").fetchall():
        l = Listing.from_row(r)
        hit = {s["name"] for s in filters.matching_searches(l, searches, now, cfg.get("_lists"))}
        existing = {x["search"] for x in conn.execute("SELECT search FROM matches WHERE uid=?", (l.uid,))}
        for name in hit - existing:
            conn.execute("INSERT INTO matches(uid,search,notified) VALUES (?,?,1)", (l.uid, name))
            n += 1
        for name in existing - hit:
            conn.execute("DELETE FROM matches WHERE uid=? AND search=?", (l.uid, name))
    conn.commit()
    return n
