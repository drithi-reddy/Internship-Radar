import argparse
import csv
import datetime as dt
import logging
import sys
import time
from pathlib import Path

import yaml

from . import config as config_mod, db, filters, lists as company_lists, notify, sources
from .ingest import ingest, rematch
from .textutil import parse_duration


def _load_cfg(path):
    return config_mod.load(path)


def _fmt_ts(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "-"


def cmd_poll(a, cfg, conn):
    known = {r["uid"] for r in conn.execute("SELECT uid FROM listings")}
    collect = cfg.get("collect", {})
    wanted = lambda title: filters.passes_collect(_Title(title), collect)
    ctx = sources.Ctx(conn, cfg["_lists"])
    listings, ok = sources.fetch_all(cfg.get("sources", []), known, wanted, ctx)
    if not ok:
        logging.error("All sources failed; nothing changed.")
        return 1
    stats = ingest(conn, listings, ok, cfg)
    logging.info("new=%(new)d matched=%(matched)d closed=%(closed)d reopened=%(reopened)d", stats)
    if not a.no_notify:
        n = notify.notify_pending(conn, cfg)
        logging.info("notifications sent: %d", n)
    return 0


class _Title:
    def __init__(self, t): self.title = t


def cmd_list(a, cfg, conn):
    sql, where, params = "SELECT DISTINCT l.* FROM listings l", [], []
    if a.search:
        sql += " JOIN matches m ON m.uid = l.uid"
        where.append("m.search = ?"); params.append(a.search)
    if not a.all:
        where.append("l.closed_at IS NULL")
    if a.since:
        where.append("l.first_seen >= ?"); params.append(time.time() - parse_duration(a.since))
    if a.company:
        where.append("l.company LIKE ?"); params.append(f"%{a.company}%")
    if a.location:
        where.append("l.locations LIKE ?"); params.append(f"%{a.location}%")
    if a.text:
        where.append("(l.title LIKE ? OR l.description LIKE ?)"); params += [f"%{a.text}%"] * 2
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY l.first_seen DESC LIMIT ?"; params.append(a.limit)
    rows = conn.execute(sql, params).fetchall()
    for r in rows:
        flag = " [CLOSED]" if r["closed_at"] else ""
        print(f"{_fmt_ts(r['first_seen'])}  {r['company']} — {r['title']}{flag}")
        print(f"    {r['locations'] or 'n/a'}\n    {r['url']}")
    print(f"\n{len(rows)} listing(s)")
    return 0


def cmd_show(a, cfg, conn):
    r = conn.execute("SELECT * FROM listings WHERE uid=?", (a.uid,)).fetchone()
    if not r:
        print("not found"); return 1
    names = [m["search"] for m in conn.execute("SELECT search FROM matches WHERE uid=?", (a.uid,))]
    print(f"{r['company']} — {r['title']}\n{r['locations']}\n{r['url']}")
    print(f"first seen {_fmt_ts(r['first_seen'])}, posted {_fmt_ts(r['posted_ts'])}, matches: {names or 'none'}\n")
    print(r["description"] or "(no description from this source)")
    return 0


def cmd_stats(a, cfg, conn):
    q = lambda s: conn.execute(s).fetchone()[0]
    print(f"open listings:   {q('SELECT COUNT(*) FROM listings WHERE closed_at IS NULL')}")
    print(f"closed listings: {q('SELECT COUNT(*) FROM listings WHERE closed_at IS NOT NULL')}")
    print(f"added last 24h:  {q('SELECT COUNT(*) FROM listings WHERE first_seen >= ' + str(time.time() - 86400))}")
    print("\nper search:")
    for r in conn.execute("SELECT search, COUNT(*) c FROM matches JOIN listings USING(uid) "
                          "WHERE closed_at IS NULL GROUP BY search ORDER BY c DESC"):
        print(f"  {r['search']:<28} {r['c']}")
    return 0


def cmd_rematch(a, cfg, conn):
    print(f"added {rematch(conn, cfg)} new match(es) (silent, no notifications)")
    return 0


def cmd_export(a, cfg, conn):
    rows = conn.execute(
        "SELECT l.*, (SELECT GROUP_CONCAT(search, '; ') FROM matches m WHERE m.uid=l.uid) AS searches "
        "FROM listings l WHERE closed_at IS NULL ORDER BY first_seen DESC").fetchall()
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["first_seen", "company", "title", "locations", "url", "source", "matched_searches"])
        for r in rows:
            w.writerow([_fmt_ts(r["first_seen"]), r["company"], r["title"], r["locations"],
                        r["url"], r["source"], r["searches"] or ""])
    print(f"wrote {len(rows)} rows to {a.out}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="tracker")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--db", default="data/listings.db")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("poll", help="fetch sources, update DB, send alerts")
    s.add_argument("--no-notify", action="store_true"); s.set_defaults(fn=cmd_poll)

    s = sub.add_parser("list", help="query the database")
    s.add_argument("--search", help="only listings matching this saved search")
    s.add_argument("--since", help="first seen within e.g. 24h, 7d")
    s.add_argument("--company"); s.add_argument("--location")
    s.add_argument("--text", help="substring in title or description")
    s.add_argument("--all", action="store_true", help="include closed listings")
    s.add_argument("--limit", type=int, default=25); s.set_defaults(fn=cmd_list)

    s = sub.add_parser("show", help="full details for one listing"); s.add_argument("uid"); s.set_defaults(fn=cmd_show)
    s = sub.add_parser("stats"); s.set_defaults(fn=cmd_stats)
    s = sub.add_parser("rematch", help="re-run saved searches over everything stored"); s.set_defaults(fn=cmd_rematch)
    s = sub.add_parser("export", help="write open listings to CSV")
    s.add_argument("--out", default="data/open_listings.csv"); s.set_defaults(fn=cmd_export)

    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = _load_cfg(a.config)
    Path(a.db).parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(a.db)
    try:
        if a.cmd in ("poll", "rematch"):
            try:
                cfg["_lists"] = company_lists.build_lists(cfg, conn)
            except company_lists.ListUnavailable as e:
                logging.error("%s -- aborting so no listings are mis-classified.", e)
                return 1
        return a.fn(a, cfg, conn)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
