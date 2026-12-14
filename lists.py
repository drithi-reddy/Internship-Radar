"""Named company lists (currently: the S&P 500, pulled from Wikipedia and cached in the DB)."""
import json
import logging
import time
from html.parser import HTMLParser

import requests

from . import db
from .companies import Matcher

log = logging.getLogger(__name__)
SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
REFRESH_AFTER = 7 * 86400


class ListUnavailable(RuntimeError):
    pass


class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.on, self.row, self.cell, self.rows = False, None, None, []

    def handle_starttag(self, tag, attrs):
        if tag == "table" and dict(attrs).get("id") == "constituents":
            self.on = True
        elif self.on and tag == "tr":
            self.row = []
        elif self.on and tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, d):
        if self.cell is not None:
            self.cell.append(d)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append("".join(self.cell).strip()); self.cell = None
        elif tag == "tr" and self.on and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.on:
            self.on = False


def parse_sp500(html_text):
    p = _Table()
    p.feed(html_text)
    return [r[1] for r in p.rows if len(r) >= 2 and r[0].lower() != "symbol" and r[1]]


def fetch_sp500():
    r = requests.get(SP500_URL, timeout=30,
                     headers={"User-Agent": "internship-radar/1.0 (personal job alert script)"})
    r.raise_for_status()
    names = parse_sp500(r.text)
    if len(names) < 400:
        raise ValueError(f"only parsed {len(names)} S&P 500 names; Wikipedia layout changed?")
    return names


SOURCES = {"wikipedia_sp500": fetch_sp500}


def build_lists(cfg, conn, now=None, fetchers=None):
    """Return {list_name: Matcher}. Refreshes weekly; falls back to the cached copy on failure.
    Raises ListUnavailable if a configured list has never been loaded."""
    now = now or time.time()
    fetchers = fetchers or SOURCES
    out = {}
    for name, spec in (cfg.get("company_lists") or {}).items():
        key = f"list:{name}"
        cached = json.loads(db.get_meta(conn, key) or "null")
        if not cached or now - cached["fetched"] > REFRESH_AFTER:
            try:
                names = fetchers[spec["source"]]()
                cached = {"fetched": now, "names": names}
                db.set_meta(conn, key, json.dumps(cached))
                log.info("company list %s refreshed: %d names", name, len(names))
            except Exception as e:
                if not cached:
                    raise ListUnavailable(f"company list '{name}' could not be loaded: {e}")
                log.warning("company list %s refresh failed (%s); using cached copy", name, e)
        names = set(cached["names"]) | set(spec.get("extra") or [])
        names -= set(spec.get("remove") or [])
        out[name] = Matcher(names)
    return out
