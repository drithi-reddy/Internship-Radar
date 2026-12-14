import html
import re

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
MAX_LEN = 20000


def clean_html(raw):
    """HTML (possibly entity-escaped, as Greenhouse returns it) -> plain text."""
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"</(p|div|li|h\d|br)>|<br\s*/?>", "\n", text, flags=re.I)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _WS.sub(" ", text).strip()
    return text[:MAX_LEN]


def parse_iso(s):
    import datetime as dt
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def parse_duration(s):
    """'90m' / '24h' / '7d' -> seconds."""
    m = re.fullmatch(r"(\d+)\s*([mhdw])", s.strip().lower())
    if not m:
        raise ValueError(f"bad duration {s!r}; use e.g. 30m, 24h, 7d, 2w")
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)]


def page_title(html_text):
    import re as _re
    m = _re.search(r"<title[^>]*>(.*?)</title>", html_text, _re.S | _re.I)
    return clean_html(m.group(1)) if m else ""


def page_text(html_text):
    import re as _re
    t = _re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", html_text, flags=_re.S | _re.I)
    return clean_html(t)


def extract_jsonld_job(html_text):
    """Return the schema.org JobPosting dict embedded in a page (most career sites have one)."""
    import json as _json
    import re as _re

    def walk(d):
        if isinstance(d, list):
            for x in d:
                yield from walk(x)
        elif isinstance(d, dict):
            yield d
            yield from walk(d.get("@graph", []))

    for m in _re.finditer(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", html_text, _re.S | _re.I):
        try:
            data = _json.loads(m.group(1).strip())
        except ValueError:
            continue
        for node in walk(data):
            t = node.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                return node
    return None


def jsonld_locations(node):
    locs = node.get("jobLocation") or []
    if isinstance(locs, dict):
        locs = [locs]
    out = []
    for loc in locs:
        a = (loc or {}).get("address") or {}
        if isinstance(a, str):
            out.append(a); continue
        parts = [a.get("addressLocality"), a.get("addressRegion")]
        s = ", ".join(p for p in parts if p)
        if s:
            out.append(s)
    return out
