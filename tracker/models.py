from dataclasses import dataclass, field
from typing import Optional

SEP = " | "


@dataclass
class Listing:
    uid: str                      # globally unique, e.g. "greenhouse:stripe:12345"
    scope: str                    # unit that is fetched atomically, e.g. "greenhouse:stripe"
    source: str                   # human-friendly source name
    company: str
    title: str
    url: str
    locations: list = field(default_factory=list)
    description: str = ""
    posted_ts: Optional[float] = None   # unix seconds, if the source knows it

    @property
    def location_str(self):
        return SEP.join(self.locations) if self.locations else "Location n/a"

    @classmethod
    def from_row(cls, r):
        return cls(uid=r["uid"], scope=r["scope"], source=r["source"], company=r["company"],
                   title=r["title"], url=r["url"],
                   locations=[x for x in (r["locations"] or "").split(SEP) if x],
                   description=r["description"] or "", posted_ts=r["posted_ts"])
