"""The Article record shared by every source, plus the local JSON store."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    body: str  # plain text
    url: str = ""
    section: str = ""
    updated_at: str = ""


class _TextExtractor(HTMLParser):
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK and tag != "li":
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html or "")
    text = "".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def save_articles(articles: list[Article], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Sorted, stable output keeps the prompt prefix byte-identical between runs,
    # which is what lets prompt caching hit.
    ordered = sorted(articles, key=lambda a: (a.section, a.title, a.id))
    path.write_text(json.dumps([asdict(a) for a in ordered], indent=2, ensure_ascii=False))


def load_articles(path: Path) -> list[Article]:
    if not path.exists():
        raise FileNotFoundError(
            f"No article index at {path}. Run `python -m helpbot sync` first."
        )
    return [Article(**row) for row in json.loads(path.read_text())]
