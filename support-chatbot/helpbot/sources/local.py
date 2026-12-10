"""A folder of exported .md / .txt / .html articles (also used for the demo).

Env:
  HELPBOT_DOCS_DIR   default ./sample_docs
  HELPBOT_DOCS_BASE_URL  optional; prefixed to the file stem to form each article URL

The first Markdown heading (or <title>) becomes the article title; the parent
folder name becomes the section.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..articles import Article, html_to_text


def fetch_articles(**_) -> list[Article]:
    root = Path(os.environ.get("HELPBOT_DOCS_DIR", "sample_docs"))
    base_url = os.environ.get("HELPBOT_DOCS_BASE_URL", "").rstrip("/")
    articles: list[Article] = []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in {".md", ".txt", ".html", ".htm"}:
            continue
        raw = path.read_text(encoding="utf-8")
        if path.suffix.lower() in {".html", ".htm"}:
            m = re.search(r"<title>(.*?)</title>", raw, re.I | re.S)
            title = m.group(1).strip() if m else path.stem
            body = html_to_text(raw)
        else:
            m = re.search(r"^#\s+(.+)$", raw, re.M)
            title = m.group(1).strip() if m else path.stem.replace("-", " ").title()
            body = raw.strip()
        rel = path.relative_to(root)
        articles.append(
            Article(
                id=f"local-{rel.with_suffix('').as_posix()}",
                title=title,
                body=body,
                url=f"{base_url}/{path.stem}" if base_url else "",
                section=rel.parent.name if rel.parent != Path(".") else "",
            )
        )
    return articles
