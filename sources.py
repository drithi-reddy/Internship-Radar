"""Fetchers. Each returns (listings, ok_scopes).

`ok_scopes` lists the scopes fetched *completely*; only those may close vanished listings,
so a failing page/board never closes anything. `known` = uids already in the DB and
`wanted(title)` = the cheap collect-filter; together they skip expensive detail requests
for listings we already have or don't care about.
"""
import logging
import os
import re
import time
from urllib.parse import quote_plus, urljoin, urlsplit, urlunsplit

import requests

from . import db
from .companies import matcher_for
from .models import Listing
from .textutil import (clean_html, extract_jsonld_job, jsonld_locations, page_text,
                       page_title, parse_iso)

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "internship-radar/1.0 (personal job alert script)"}


class Ctx:
    """Run context: DB handle (for per-source throttling) and named company lists."""
    def __init__(self, conn=None, lists=None, now=None):
        self.conn, self.lists, self.now = conn, lists or {}, now or time.time()

    def due(self, name, minutes):
        if not minutes or self.conn is None:
            return True
        last = db.get_meta(self.conn, f"last_fetch:{name}")
        return last is None or self.now - float(last) >= minutes * 60

    def mark(self, name):
        if self.conn is not None:
            db.set_meta(self.conn, f"last_fetch:{name}", str(self.now))

    def company_ok(self, company, flt):
        if not flt:
            return True
        if any(self.lists[n](company) for n in flt.get("lists", []) if n in self.lists):
            return True
        names = tuple(flt.get("names", []))
        return bool(names) and matcher_for(names)(company)


# ---------- http helpers ----------
def _get(url, timeout=30, **kw):
    r = requests.get(url, headers=HEADERS, timeout=timeout, **kw)
    r.raise_for_status()
    return r


def _get_json(url, timeout=30, **kw):
    return _get(url, timeout, **kw).json()


def _post_json(url, body, timeout=30):
    r = requests.post(url, json=body, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _pretty(slug):
    return slug.replace("-", " ").replace("_", " ").title()


# ---------- generic HTML scraping (iCIMS, Talemetry, any server-rendered job list) ----------
_A = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.S | re.I)


def find_links(html_text, base_url, link_regex, keep_query=False):
    """-> {key: (clean_url, anchor_title)} for hrefs matching link_regex (group 1 = stable id)."""
    rx, out = re.compile(link_regex), {}
    for href, inner in _A.findall(html_text):
        absu = urljoin(base_url, href.replace("&amp;", "&"))
        m = rx.search(absu)
        if not m:
            continue
        key = m.group(1) if m.groups() else absu
        sp = urlsplit(absu)
        url = urlunsplit((sp.scheme, sp.netloc, sp.path, sp.query if keep_query else "", ""))
        title = clean_html(inner)
        if key not in out or (title and not out[key][1]):
            out[key] = (url, title)
    return out


def scrape_detail(url, fallback_title=""):
    """-> (title, description, locations, posted_ts) from a job page (JSON-LD first)."""
    html_text = _get(url).text
    node = extract_jsonld_job(html_text)
    if node:
        return (clean_html(node.get("title")) or fallback_title or page_title(html_text),
                clean_html(node.get("description")), jsonld_locations(node),
                parse_iso(node.get("datePosted")))
    return fallback_title or page_title(html_text), page_text(html_text)[:20000], [], None


def scrape_site(src, known, wanted, scope, page_urls, link_regex, detail_suffix=""):
    """Walk (possibly paginated) listing pages, then fetch details for new, wanted links."""
    company = src.get("company") or src["name"]
    start, max_pages = src.get("start_page", 1), src.get("max_pages", 8)
    found, complete = {}, True
    for tmpl in page_urls:
        paged = "{page}" in tmpl
        for i in range(start, start + (max_pages if paged else 1)):
            url = tmpl.replace("{page}", str(i))
            try:
                html_text = _get(url).text
            except requests.HTTPError as e:
                if paged and i > start and e.response is not None and e.response.status_code == 404:
                    break           # ran past the last page
                log.warning("%s: %s failed: %s", scope, url, e); complete = False; break
            except Exception as e:
                log.warning("%s: %s failed: %s", scope, url, e); complete = False; break
            links = find_links(html_text, url, link_regex, src.get("keep_query", False))
            fresh = {k: v for k, v in links.items() if k not in found}
            found.update(fresh)
            if not fresh:
                break

    out = []
    for key, (url, atitle) in found.items():
        if atitle and not wanted(atitle):
            continue
        uid = f"{scope}:{key}"
        title, desc, locs, ts = atitle, "", [], None
        if uid not in known:
            try:
                title, desc, locs, ts = scrape_detail(url + detail_suffix, atitle)
            except Exception as e:
                log.warning("%s detail failed (retry next run): %s", uid, e)
                complete = False
                continue
        out.append(Listing(uid=uid, scope=scope, source=src["name"], company=company, title=title,
                           url=url, locations=locs, description=desc, posted_ts=ts))
    return out, ({scope} if complete else set())


def fetch_icims(src, known, wanted, ctx):
    portal = src["portal"]
    kws = src.get("keywords", ["intern"])
    pages = [f"https://{portal}/jobs/search?ss=1&searchKeyword={quote_plus(k)}&in_iframe=1&pr={{page}}"
             for k in kws]
    src = {"start_page": 0, "max_pages": 6, **src}     # iCIMS pages are 0-indexed
    return scrape_site(src, known, wanted, f"icims:{portal}", pages,
                       r"/jobs/(\d+)/[^/?#]+/job", detail_suffix="?in_iframe=1")


def fetch_html_links(src, known, wanted, ctx):
    scope = f"html:{src['name']}"
    return scrape_site(src, known, wanted, scope, src["pages"], src["link_regex"])


# ---------- Workday (used by a large share of big employers) ----------
def fetch_workday(src, known, wanted, ctx):
    """src.sites: [{company, host, tenant, site, search?: [terms]}].
    Uses the same public JSON endpoints the career sites' own front-end calls."""
    out, ok = [], set()
    for site in src.get("sites", []):
        host, tenant, board, company = site["host"], site["tenant"], site["site"], site["company"]
        scope = f"workday:{tenant}:{board}"
        base = f"https://{host}/wday/cxs/{tenant}/{board}"
        terms = site.get("search") or src.get("search") or ["intern"]
        posts, complete = {}, True
        for term in terms:
            offset, total = 0, None
            while total is None or offset < min(total, 400):
                try:
                    data = _post_json(f"{base}/jobs", {"appliedFacets": {}, "limit": 20,
                                                       "offset": offset, "searchText": term})
                except Exception as e:
                    log.warning("%s search %r failed: %s", scope, term, e); complete = False; break
                if total is None:
                    total = data.get("total", 0)     # Workday only reports total on the first page
                page = data.get("jobPostings") or []
                for p in page:
                    if p.get("externalPath"):
                        posts[p["externalPath"]] = p
                if not page:
                    break
                offset += 20
        for path, p in posts.items():
            if not wanted(p.get("title", "")):
                continue
            uid = f"{scope}:{path}"
            desc, ts, url = "", None, f"https://{host}/{board}{path}"
            loc = p.get("locationsText")
            if uid not in known:
                try:
                    info = _get_json(f"{base}{path}").get("jobPostingInfo", {})
                except Exception as e:
                    log.warning("%s detail failed (retry next run): %s", uid, e)
                    complete = False
                    continue
                desc = clean_html(info.get("jobDescription"))
                ts = parse_iso(info.get("startDate"))
                url = info.get("externalUrl") or url
                loc = info.get("location") or loc
            out.append(Listing(uid=uid, scope=scope, source=src["name"], company=company,
                               title=p.get("title", ""), url=url,
                               locations=[loc] if loc else [], description=desc, posted_ts=ts))
        if complete:
            ok.add(scope)
    return out, ok


# ---------- Adzuna job aggregator (broad coverage; free API key required) ----------
def fetch_adzuna(src, known, wanted, ctx):
    app_id, app_key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        log.info("Adzuna skipped: set ADZUNA_APP_ID / ADZUNA_APP_KEY (free at developer.adzuna.com)")
        return [], set()
    if not ctx.due(src["name"], src.get("min_interval_minutes", 0)):
        return [], set()
    scope, out, complete = f"adzuna:{src['name']}", [], True
    for q in src.get("queries", []):
        for page in range(1, src.get("pages", 2) + 1):
            try:
                data = _get_json(f"https://api.adzuna.com/v1/api/jobs/{src.get('country', 'us')}/search/{page}",
                                 params={"app_id": app_id, "app_key": app_key, "results_per_page": 50,
                                         "what": q, "sort_by": "date",
                                         "max_days_old": src.get("max_days_old", 30)})
            except Exception as e:
                log.warning("adzuna %r p%d failed: %s", q, page, e); complete = False; break
            res = data.get("results") or []
            for j in res:
                if not wanted(j.get("title", "")):
                    continue
                loc = (j.get("location") or {}).get("display_name")
                out.append(Listing(uid=f"adzuna:{j['id']}", scope=scope, source=src["name"],
                                   company=(j.get("company") or {}).get("display_name", "?"),
                                   title=clean_html(j.get("title")), url=j.get("redirect_url", ""),
                                   locations=[loc] if loc else [],
                                   description=clean_html(j.get("description")),
                                   posted_ts=parse_iso(j.get("created"))))
            if len(res) < 50:
                break
    if complete:
        ctx.mark(src["name"])
    return out, ({scope} if complete else set())


# ---------- plain ATS board APIs ----------
def fetch_greenhouse(src, known, wanted, ctx):
    out, ok = [], set()
    for board in src.get("boards", []):
        scope = f"greenhouse:{board}"
        base = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
        try:
            jobs = _get_json(base).get("jobs", [])
        except Exception as e:
            log.warning("%s failed: %s", scope, e); continue
        board_ok = True
        for j in jobs:
            if not wanted(j.get("title", "")):
                continue
            uid = f"{scope}:{j['id']}"
            loc = (j.get("location") or {}).get("name")
            desc, ts = "", parse_iso(j.get("updated_at"))
            if uid not in known:
                try:
                    d = _get_json(f"{base}/{j['id']}")
                    desc = clean_html(d.get("content"))
                    ts = parse_iso(d.get("first_published")) or ts
                except Exception as e:
                    log.warning("%s detail failed (retry next run): %s", uid, e)
                    board_ok = False
                    continue
            out.append(Listing(uid=uid, scope=scope, source=src["name"], company=_pretty(board),
                               title=j.get("title", ""), url=j.get("absolute_url", ""),
                               locations=[loc] if loc else [], description=desc, posted_ts=ts))
        if board_ok:
            ok.add(scope)
    return out, ok


def fetch_lever(src, known, wanted, ctx):
    out, ok = [], set()
    for co in src.get("companies", []):
        scope = f"lever:{co}"
        try:
            data = _get_json(f"https://api.lever.co/v0/postings/{co}?mode=json")
        except Exception as e:
            log.warning("%s failed: %s", scope, e); continue
        for j in data:
            if not wanted(j.get("text", "")):
                continue
            parts = [j.get("descriptionPlain", "")]
            for lst in j.get("lists", []) or []:
                parts.append(f"{lst.get('text', '')}: {clean_html(lst.get('content'))}")
            parts.append(j.get("additionalPlain", ""))
            created, loc = j.get("createdAt"), (j.get("categories") or {}).get("location")
            out.append(Listing(uid=f"{scope}:{j['id']}", scope=scope, source=src["name"],
                               company=_pretty(co), title=j.get("text", ""), url=j.get("hostedUrl", ""),
                               locations=[loc] if loc else [],
                               description="\n".join(p for p in parts if p)[:20000],
                               posted_ts=created / 1000 if created else None))
        ok.add(scope)
    return out, ok


def fetch_ashby(src, known, wanted, ctx):
    out, ok = [], set()
    for board in src.get("boards", []):
        scope = f"ashby:{board}"
        try:
            data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        except Exception as e:
            log.warning("%s failed: %s", scope, e); continue
        for j in data.get("jobs", []):
            if j.get("isListed") is False or not wanted(j.get("title", "")):
                continue
            desc = j.get("descriptionPlain") or clean_html(j.get("descriptionHtml"))
            out.append(Listing(uid=f"{scope}:{j['id']}", scope=scope, source=src["name"],
                               company=_pretty(board), title=j.get("title", ""), url=j.get("jobUrl", ""),
                               locations=[j["location"]] if j.get("location") else [],
                               description=(desc or "")[:20000], posted_ts=parse_iso(j.get("publishedAt"))))
        ok.add(scope)
    return out, ok


FETCHERS = {"icims": fetch_icims, "html_links": fetch_html_links, "workday": fetch_workday,
            "adzuna": fetch_adzuna, "greenhouse": fetch_greenhouse, "lever": fetch_lever,
            "ashby": fetch_ashby}


def fetch_all(sources_cfg, known, wanted, ctx=None):
    ctx = ctx or Ctx()
    listings, ok = [], set()
    for src in sources_cfg:
        if src.get("enabled") is False:
            continue
        fn = FETCHERS.get(src.get("type"))
        if not fn:
            log.error("Unknown source type: %s", src.get("type")); continue
        try:
            got, scopes = fn(src, known, wanted, ctx)
            flt = src.get("company_filter")
            if flt:
                got = [l for l in got if ctx.company_ok(l.company, flt)]
            listings.extend(got)
            ok |= scopes
            log.info("%s: %d listings (%d scope(s) ok)", src.get("name"), len(got), len(scopes))
        except Exception as e:
            log.error("%s failed: %s", src.get("name"), e)
    return listings, ok
