"""Company-name normalisation + matching.

"Skadden, Arps, Slate, Meagher & Flom LLP" must match the target "Skadden";
"JPMorgan Chase & Co." must match "JPMorgan Chase". Names are lower-cased, punctuation and
corporate suffixes are stripped, and a target matches when it equals the company or is a
leading whole-word prefix of it. Single short words ("Target", "Visa") match exactly only,
to avoid "Target Hospitality" style false positives; write "UBS*" to opt in to prefix matching.
"""
import re
from functools import lru_cache

_SUFFIX = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
           "plc", "llc", "llp", "lp", "and", "holdings", "na", "us", "usa"}


def norm(name):
    s = re.sub(r"\(.*?\)", " ", (name or "").lower())
    s = s.replace("&", " and ")
    toks = re.sub(r"[^a-z0-9 ]+", " ", s).split()
    while toks and toks[-1] in _SUFFIX:
        toks.pop()
    if toks and toks[0] == "the":
        toks.pop(0)
    return " ".join(toks)


class Matcher:
    def __init__(self, names):
        self.exact, self.prefix = set(), set()
        for n in names:
            force_prefix = n.strip().endswith("*")      # "UBS*" -> also matches "UBS Financial Services"
            k = norm(n.strip().rstrip("*"))
            if not k:
                continue
            self.exact.add(k)
            if force_prefix or len(k.split()) >= 2 or len(k) >= 7:
                self.prefix.add(k)

    def __call__(self, company):
        toks = norm(company).split()
        if not toks:
            return False
        if " ".join(toks) in self.exact:
            return True
        return any(" ".join(toks[:i]) in self.prefix for i in range(1, len(toks)))


@lru_cache(maxsize=256)
def matcher_for(names):
    return Matcher(names)
