"""Keyword matching.

Keywords match whole words, case-insensitively ("ml" will not match "html").
Add a trailing * for prefix matching ("python*" matches "pythonic").
Multi-word phrases work ("machine learning").
"""
import re
import time
from functools import lru_cache

from .companies import matcher_for


@lru_cache(maxsize=4096)
def _pattern(keyword):
    k = keyword.strip().lower()
    prefix = k.endswith("*")
    k = k.rstrip("*")
    return re.compile(r"(?<!\w)" + re.escape(k) + ("" if prefix else r"(?!\w)"))


def has_any(text, keywords):
    return any(_pattern(k).search(text) for k in keywords or [])


def has_all(text, keywords):
    return all(_pattern(k).search(text) for k in keywords or [])


def passes_collect(l, collect):
    """Coarse gate deciding what is stored in the database at all."""
    t = l.title.lower()
    if collect.get("title_include") and not has_any(t, collect["title_include"]):
        return False
    if collect.get("title_exclude") and has_any(t, collect["title_exclude"]):
        return False
    return True


def matches_search(l, s, now=None, lists=None):
    title = l.title.lower()
    text = f"{title}\n{l.description.lower()}"

    if s.get("title_any") and not has_any(title, s["title_any"]):
        return False
    if s.get("title_not") and has_any(title, s["title_not"]):
        return False
    if s.get("require_all") and not has_all(text, s["require_all"]):
        return False
    if s.get("require_any") and not has_any(text, s["require_any"]):
        return False
    if s.get("exclude") and has_any(text, s["exclude"]):
        return False

    if s.get("companies") and not matcher_for(tuple(s["companies"]))(l.company):
        return False
    if s.get("exclude_companies") and matcher_for(tuple(s["exclude_companies"]))(l.company):
        return False
    if s.get("companies_in"):
        # unknown/unloaded list => fail closed rather than alert on everything
        if not any(n in (lists or {}) and lists[n](l.company) for n in s["companies_in"]):
            return False

    locs = " ".join(l.locations).lower()
    if s.get("locations") and locs and not any(x.lower() in locs for x in s["locations"]):
        return False   # no location info at all -> let it through rather than silently drop
    if s.get("exclude_locations") and any(x.lower() in locs for x in s["exclude_locations"]):
        return False

    if s.get("max_age_days") and l.posted_ts:
        if (now or time.time()) - l.posted_ts > s["max_age_days"] * 86400:
            return False
    return True


def matching_searches(l, searches, now=None, lists=None):
    return [s for s in searches if matches_search(l, s, now, lists)]
