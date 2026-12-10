"""Intercom Help Center articles.

Env:
  INTERCOM_ACCESS_TOKEN   required (Developer Hub -> your app -> Authentication)
  INTERCOM_API_BASE       default https://api.intercom.io (EU: https://api.eu.intercom.io)
"""

from __future__ import annotations

import os

from ..articles import Article, html_to_text
from ._http import get_json


def fetch_articles(**_) -> list[Article]:
    base = os.environ.get("INTERCOM_API_BASE", "https://api.intercom.io").rstrip("/")
    headers = {
        "Authorization": f"Bearer {os.environ['INTERCOM_ACCESS_TOKEN']}",
        "Intercom-Version": "2.11",
    }
    articles: list[Article] = []
    page_no = 1
    while True:
        page = get_json(f"{base}/articles?per_page=50&page={page_no}", headers)
        for a in page.get("data", []):
            if a.get("state") != "published":
                continue
            articles.append(
                Article(
                    id=f"intercom-{a['id']}",
                    title=a.get("title") or "(untitled)",
                    body=html_to_text(a.get("body") or ""),
                    url=a.get("url") or "",
                    updated_at=str(a.get("updated_at") or ""),
                )
            )
        pages = page.get("pages") or {}
        if not pages.get("next") or page_no >= int(pages.get("total_pages") or page_no):
            break
        page_no += 1
    return articles
