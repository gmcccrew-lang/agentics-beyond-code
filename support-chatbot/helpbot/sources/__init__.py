"""Help-center sources. Each returns a list of Article records.

Add a platform by writing a `fetch_articles(**settings) -> list[Article]`
function in a new module and registering it in SOURCES.
"""

from __future__ import annotations

from . import intercom, local, zendesk

SOURCES = {
    "zendesk": zendesk.fetch_articles,
    "intercom": intercom.fetch_articles,
    "local": local.fetch_articles,
}
