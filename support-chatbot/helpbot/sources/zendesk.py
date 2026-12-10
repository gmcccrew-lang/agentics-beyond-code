"""Zendesk Guide (Help Center) articles.

Env:
  ZENDESK_SUBDOMAIN   e.g. "acme" for acme.zendesk.com (required)
  ZENDESK_LOCALE      e.g. "en-us" (default)
  ZENDESK_EMAIL, ZENDESK_API_TOKEN
                      optional; needed only if your help center is restricted.
                      Public help centers can be read without credentials.
"""

from __future__ import annotations

import base64
import os

from ..articles import Article, html_to_text
from ._http import get_json


def fetch_articles(**_) -> list[Article]:
    subdomain = os.environ["ZENDESK_SUBDOMAIN"]
    locale = os.environ.get("ZENDESK_LOCALE", "en-us")
    headers = {}
    email, token = os.environ.get("ZENDESK_EMAIL"), os.environ.get("ZENDESK_API_TOKEN")
    if email and token:
        cred = base64.b64encode(f"{email}/token:{token}".encode()).decode()
        headers["Authorization"] = f"Basic {cred}"

    base = f"https://{subdomain}.zendesk.com/api/v2/help_center/{locale}"
    sections = {}
    url: str | None = f"{base}/sections.json?per_page=100"
    while url:
        page = get_json(url, headers)
        sections.update({s["id"]: s["name"] for s in page.get("sections", [])})
        url = page.get("next_page")

    articles: list[Article] = []
    url = f"{base}/articles.json?per_page=100"
    while url:
        page = get_json(url, headers)
        for a in page.get("articles", []):
            if a.get("draft"):
                continue
            articles.append(
                Article(
                    id=f"zendesk-{a['id']}",
                    title=a.get("title") or "(untitled)",
                    body=html_to_text(a.get("body") or ""),
                    url=a.get("html_url") or "",
                    section=sections.get(a.get("section_id"), ""),
                    updated_at=a.get("updated_at") or "",
                )
            )
        url = page.get("next_page")
    return articles
