"""Choose which articles go into the prompt.

Small help centers (the common case) fit in Claude's 1M-token context, so the
whole corpus is sent once at the start of a conversation and prompt-cached.
Only when the corpus is larger than HELPBOT_FULL_CORPUS_CHARS do we fall back
to per-question BM25 retrieval.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from .articles import Article

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by can do does for from how i in is it my of on or "
    "the to what when where which who why with you your".split()
)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def corpus_chars(articles: list[Article]) -> int:
    return sum(len(a.title) + len(a.body) for a in articles)


class BM25:
    def __init__(self, articles: list[Article], k1: float = 1.5, b: float = 0.75):
        self.articles = articles
        self.k1, self.b = k1, b
        # Titles count double: they are short, dense statements of the topic.
        self.docs = [Counter(_tokens(f"{a.title} {a.title} {a.section} {a.body}")) for a in articles]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df = Counter(t for d in self.docs for t in d)
        n = len(articles)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 8) -> list[Article]:
        q = _tokens(query)
        scored = []
        for i, d in enumerate(self.docs):
            s = 0.0
            for t in q:
                if t in d:
                    tf = d[t]
                    s += self.idf[t] * tf * (self.k1 + 1) / (
                        tf + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1))
                    )
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [self.articles[i] for _, i in scored[:k]]
