"""The chatbot: grounds Claude's answers in help-center articles, with citations.

How a request is built
----------------------
Each user turn is a list of content blocks: zero or more `document` blocks
(help-center articles, citations enabled) followed by the question text.

* Full-corpus mode (default when the help center fits): every article is
  attached to the *first* user turn only. The conversation is append-only, so
  the large article prefix is prompt-cached and later turns pay cache-read
  rates for it.
* Retrieval mode (large help centers): each turn attaches the top BM25 matches
  that have not been sent earlier in the conversation.

History is kept append-only (earlier turns are never edited), which both keeps
the prompt cache warm and satisfies preserved thinking's history check on
current Claude models (Haiku 5.5, Sonnet 5.5, Opus 5.5).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass, field

import anthropic

from .articles import Article
from .retrieval import BM25, corpus_chars

MODEL = os.environ.get("HELPBOT_MODEL", "claude-haiku-5-5")
EFFORT = os.environ.get("HELPBOT_EFFORT", "medium")  # low | medium | high | xhigh | max
# Claude Haiku 5.5 bills 5x more per token once a prompt passes 100K tokens, so
# keep the whole-corpus prompt well under that (~60-80K tokens) on Haiku.
_DEFAULT_FULL_CORPUS = "250000" if "haiku" in MODEL else "1500000"
FULL_CORPUS_CHARS = int(os.environ.get("HELPBOT_FULL_CORPUS_CHARS", _DEFAULT_FULL_CORPUS))
# Models that accept server-side refusal fallbacks (Claude Haiku 5.5 has none).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
                   "claude-fable-5-2", "claude-fable-5-1"}
TOP_K = int(os.environ.get("HELPBOT_TOP_K", "8"))
PRODUCT_NAME = os.environ.get("HELPBOT_PRODUCT_NAME", "our product")
SUPPORT_CONTACT = os.environ.get(
    "HELPBOT_SUPPORT_CONTACT", "contact our support team through the help center"
)
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = f"""You are the support assistant for {PRODUCT_NAME}. Customers ask you questions in a chat widget on the help center.

Answer only from the help-center articles provided in the conversation. They are the source of truth for how {PRODUCT_NAME} works, what it costs, and what its policies are. When an article answers the question, give the answer directly and cite the passages you relied on.

When the articles don't cover the question, or only partly cover it, say what you could find and what you couldn't, and tell the customer they can {SUPPORT_CONTACT}. Don't fill gaps with guesses about features, prices, dates, or policies: a confident wrong answer costs the customer more than a handoff does.

You can't see or change customer accounts, orders, or billing. For anything that needs that, explain the self-service steps if an article describes them; otherwise point the customer to {SUPPORT_CONTACT}.

Keep replies short and conversational: lead with the answer, use numbered steps for procedures, and skip preamble. Reply in the customer's language. Stay on topics related to {PRODUCT_NAME}; politely decline unrelated requests."""

REFUSAL_REPLY = f"Sorry, I can't help with that here. Please {SUPPORT_CONTACT}."


@dataclass
class Source:
    title: str
    url: str
    quote: str


@dataclass
class Conversation:
    messages: list[dict] = field(default_factory=list)
    sent: list[Article] = field(default_factory=list)  # document order across the request


def _document_block(article: Article) -> dict:
    context = "\n".join(
        x for x in (f"Section: {article.section}" if article.section else "",
                    f"URL: {article.url}" if article.url else "",
                    f"Last updated: {article.updated_at}" if article.updated_at else "") if x
    )
    block = {
        "type": "document",
        "source": {"type": "text", "media_type": "text/plain", "data": article.body},
        "title": article.title,
        "citations": {"enabled": True},
    }
    if context:
        block["context"] = context
    return block


def _echo_content(content: list) -> list:
    """Assistant content to store in history.

    Normally the response content verbatim. After a mid-output fallback, the
    blocks the declined model produced before the last `fallback` block must not
    be echoed if they are thinking / tool_use blocks; the fallback block itself
    stays in place.
    """
    last_fb = max((i for i, b in enumerate(content) if b.type == "fallback"), default=-1)
    if last_fb < 0:
        return list(content)
    drop = {"thinking", "redacted_thinking", "tool_use"}
    return [b for i, b in enumerate(content) if i >= last_fb or b.type not in drop]


class HelpBot:
    def __init__(self, articles: list[Article], client: anthropic.Anthropic | None = None):
        self.articles = [a for a in articles if a.body.strip()]
        if not self.articles:
            raise ValueError("No articles with content. Check your sync settings.")
        self.client = client or anthropic.Anthropic()
        self.full_corpus = corpus_chars(self.articles) <= FULL_CORPUS_CHARS
        self.index = None if self.full_corpus else BM25(self.articles)

    @property
    def mode(self) -> str:
        return "full-corpus" if self.full_corpus else f"retrieval (top {TOP_K})"

    def _docs_for_turn(self, conv: Conversation, question: str) -> list[Article]:
        if self.full_corpus:
            return [] if conv.sent else list(self.articles)
        seen = {a.id for a in conv.sent}
        return [a for a in self.index.search(question, k=TOP_K) if a.id not in seen]

    def stream_reply(self, conv: Conversation, question: str) -> Iterator[dict]:
        """Yields {"type": "text", "text": ...} chunks, then one
        {"type": "done", "sources": [Source, ...], "refused": bool}."""
        new_docs = self._docs_for_turn(conv, question)
        user_content = [_document_block(a) for a in new_docs]
        if self.full_corpus and new_docs:
            # Breakpoint after the last article: every conversation starts with
            # the same system prompt + articles, so this prefix is shared (and
            # cache-read) across all customers, not just within one chat.
            user_content[-1]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
        user_content.append({"type": "text", "text": question})
        conv.messages.append({"role": "user", "content": user_content})
        sent_before = len(conv.sent)
        conv.sent.extend(new_docs)

        extra = {}
        if MODEL in FALLBACK_MODELS:
            # On a policy decline, the API re-runs the request on the
            # server-chosen fallback model inside the same call.
            extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        try:
            with self.client.beta.messages.stream(
                model=MODEL,
                max_tokens=64000,
                system=SYSTEM_PROMPT,
                messages=conv.messages,
                output_config={"effort": EFFORT},
                cache_control={"type": "ephemeral"},  # caches the growing conversation prefix
                **extra,
            ) as stream:
                for text in stream.text_stream:
                    yield {"type": "text", "text": text}
                message = stream.get_final_message()
        except Exception:
            # Leave history as it was so the user can simply retry.
            conv.messages.pop()
            del conv.sent[sent_before:]
            raise

        if message.stop_reason == "refusal":
            conv.messages.pop()
            del conv.sent[sent_before:]
            yield {"type": "text", "text": REFUSAL_REPLY}
            yield {"type": "done", "sources": [], "refused": True}
            return

        conv.messages.append({"role": "assistant", "content": _echo_content(message.content)})
        yield {"type": "done", "sources": self._sources(conv, message), "refused": False}

    @staticmethod
    def _sources(conv: Conversation, message) -> list[Source]:
        out: dict[str, Source] = {}
        for block in message.content:
            if block.type != "text":
                continue
            for c in block.citations or []:
                idx = getattr(c, "document_index", None)
                if idx is None or idx >= len(conv.sent):
                    continue
                art = conv.sent[idx]
                if art.id not in out:
                    out[art.id] = Source(art.title, art.url, c.cited_text.strip())
        return list(out.values())
