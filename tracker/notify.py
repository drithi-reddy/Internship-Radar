"""Push notifications via ntfy (https://ntfy.sh). Install the ntfy app and subscribe to your topic."""
import logging
import os
import time

import requests

from .models import Listing

log = logging.getLogger(__name__)
STALE_AFTER = 24 * 3600   # never alert on things first seen more than a day ago


def configured():
    return bool(os.environ.get("NTFY_TOPIC"))


def _publish(title, message, click=None, tags=None, priority=3):
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    payload = {"topic": os.environ["NTFY_TOPIC"], "title": title[:250], "message": message,
               "tags": tags or [], "priority": priority}
    if click:
        payload["click"] = click
    headers = {}
    if os.environ.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    # JSON publishing (POST to server root) keeps unicode in titles safe.
    requests.post(server, json=payload, headers=headers, timeout=20).raise_for_status()


def send_listing(l, searches, priority=3):
    _publish(f"{l.company}: {l.title}", f"{l.location_str}\nmatched: {', '.join(searches)}",
             click=l.url or None, tags=["briefcase"], priority=priority)


def send_summary(items):
    lines = [f"• {l.company}: {l.title}" for l, _ in items[:15]]
    if len(items) > 15:
        lines.append(f"…and {len(items) - 15} more")
    _publish(f"{len(items)} more new internships", "\n".join(lines), tags=["page_facing_up"], priority=2)


class NtfySender:
    send_listing = staticmethod(send_listing)
    send_summary = staticmethod(send_summary)


def notify_pending(conn, cfg, sender=None, now=None):
    """Send alerts for unnotified matches. Failures leave rows unnotified so they retry."""
    now = now or time.time()
    sender = sender or NtfySender
    rows = conn.execute(
        "SELECT l.*, m.search FROM matches m JOIN listings l ON l.uid=m.uid "
        "WHERE m.notified=0 AND l.closed_at IS NULL").fetchall()
    if not rows:
        return 0

    by_uid, listings = {}, {}
    for r in rows:
        by_uid.setdefault(r["uid"], []).append(r["search"])
        listings[r["uid"]] = Listing.from_row(r)
    first_seen = {r["uid"]: r["first_seen"] for r in rows}

    fresh = []
    for uid, l in listings.items():
        if now - first_seen[uid] > STALE_AFTER:
            _mark(conn, uid)          # too old to be useful; clear silently
        else:
            fresh.append((l, by_uid[uid]))
    conn.commit()
    if not fresh:
        return 0
    if sender is NtfySender and not configured():
        log.warning("%d alert(s) pending but NTFY_TOPIC is not set", len(fresh))
        return 0

    prio = {x["name"]: x.get("priority", 3) for x in cfg.get("searches", [])}
    fresh.sort(key=lambda x: x[0].posted_ts or 0, reverse=True)
    limit = cfg.get("notify", {}).get("max_individual", 8)
    sent = 0
    try:
        for l, names in fresh[:limit]:
            sender.send_listing(l, names, max(prio.get(n, 3) for n in names))
            _mark(conn, l.uid); conn.commit(); sent += 1
        tail = fresh[limit:]
        if tail:
            sender.send_summary(tail)
            for l, _ in tail:
                _mark(conn, l.uid)
            conn.commit(); sent += len(tail)
    except Exception as e:
        log.error("Notification failed; will retry next run: %s", e)
    return sent


def _mark(conn, uid):
    conn.execute("UPDATE matches SET notified=1 WHERE uid=?", (uid,))
