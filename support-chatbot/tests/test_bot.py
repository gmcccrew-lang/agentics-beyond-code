"""Offline tests: a fake client stands in for the Claude API."""

from __future__ import annotations

import copy
from types import SimpleNamespace as NS

import pytest

from helpbot import bot as botmod
from helpbot.articles import Article, html_to_text
from helpbot.bot import Conversation, HelpBot
from helpbot.retrieval import BM25
from helpbot.sources import local

ARTICLES = [
    Article("a1", "Reset your password", "Click Forgot password? on the sign-in page.", "https://h/a1", "Account"),
    Article("a2", "Refund policy", "Annual plans are refundable within 30 days.", "https://h/a2", "Billing"),
    Article("a3", "Empty", "   "),
]


class FakeStream:
    def __init__(self, message):
        self.message = message
        self.text_stream = iter(b.text for b in message.content if b.type == "text")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return FakeStream(self.replies.pop(0))


def text(t, citations=None):
    return NS(type="text", text=t, citations=citations)


def cite(idx, quote):
    return NS(type="char_location", document_index=idx, cited_text=quote)


def reply(*blocks, stop="end_turn"):
    return NS(content=list(blocks), stop_reason=stop)


def test_full_corpus_sent_once_and_cached():
    client = FakeClient([
        reply(text("Use Forgot password.", [cite(0, "Click Forgot password?")])),
        reply(text("Within 30 days.", [cite(1, "refundable within 30 days")])),
    ])
    bot = HelpBot(ARTICLES, client=client)
    assert bot.mode == "full-corpus"
    assert len(bot.articles) == 2  # empty article skipped
    conv = Conversation()

    events = list(bot.stream_reply(conv, "how do I reset my password?"))
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Use Forgot password."
    done = events[-1]
    assert [s.title for s in done["sources"]] == ["Reset your password"]

    first = client.calls[0]
    assert first["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in first and "betas" not in first  # Haiku 5.5 has no server-side fallback
    assert "thinking" not in first and "temperature" not in first
    content = first["messages"][0]["content"]
    assert [b["type"] for b in content] == ["document", "document", "text"]
    assert content[1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert content[0]["citations"] == {"enabled": True}

    list(bot.stream_reply(conv, "refunds?"))
    second = client.calls[1]["messages"]
    # Append-only: earlier turns are byte-identical, the new turn has no documents.
    assert second[:2] == client.calls[0]["messages"] + [second[1]]
    assert second[0] == client.calls[0]["messages"][0]
    assert second[2]["content"] == [{"type": "text", "text": "refunds?"}]
    # document_index 1 maps to the second article sent in turn 1
    assert len(conv.messages) == 4


def test_fallbacks_sent_for_models_that_support_them(monkeypatch):
    monkeypatch.setattr(botmod, "MODEL", "claude-opus-5-5")
    client = FakeClient([reply(text("ok"))])
    list(HelpBot(ARTICLES, client=client).stream_reply(Conversation(), "hi"))
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["fallbacks"] == "default" and call["betas"] == ["server-side-fallback-2026-07-01"]


def test_refusal_rolls_back_turn():
    client = FakeClient([reply(stop="refusal")])
    bot = HelpBot(ARTICLES, client=client)
    conv = Conversation()
    events = list(bot.stream_reply(conv, "something off-limits"))
    assert events[-1] == {"type": "done", "sources": [], "refused": True}
    assert conv.messages == [] and conv.sent == []


def test_api_error_rolls_back_turn():
    class Boom(FakeClient):
        def _stream(self, **kwargs):
            raise RuntimeError("network")

    bot = HelpBot(ARTICLES, client=Boom([]))
    conv = Conversation()
    with pytest.raises(RuntimeError):
        list(bot.stream_reply(conv, "hi"))
    assert conv.messages == [] and conv.sent == []


def test_retrieval_mode_sends_new_matches_each_turn(monkeypatch):
    monkeypatch.setattr(botmod, "FULL_CORPUS_CHARS", 10)
    client = FakeClient([reply(text("a")), reply(text("b")), reply(text("c"))])
    bot = HelpBot(ARTICLES, client=client)
    assert bot.mode.startswith("retrieval")
    conv = Conversation()
    list(bot.stream_reply(conv, "password reset"))
    titles = [b["title"] for b in client.calls[0]["messages"][0]["content"] if b["type"] == "document"]
    assert titles == ["Reset your password"]
    list(bot.stream_reply(conv, "refund annual plan"))
    titles = [b["title"] for b in client.calls[1]["messages"][2]["content"] if b["type"] == "document"]
    assert titles == ["Refund policy"]
    list(bot.stream_reply(conv, "password again"))  # already sent: not re-attached
    assert client.calls[2]["messages"][4]["content"] == [{"type": "text", "text": "password again"}]


def test_fallback_echo_drops_pre_boundary_thinking():
    content = [
        NS(type="thinking"),
        text("partial"),
        NS(type="fallback"),
        NS(type="thinking"),
        text("rest"),
    ]
    kept = botmod._echo_content(content)
    assert [b.type for b in kept] == ["text", "fallback", "thinking", "text"]


def test_bm25_ranks_title_match_first():
    idx = BM25([a for a in ARTICLES if a.body.strip()])
    assert idx.search("refund")[0].id == "a2"


def test_html_to_text():
    assert html_to_text("<p>Hi <b>there</b></p><ul><li>one</li><li>two</li></ul><script>x()</script>") == "Hi there\n\n- one\n- two"


def test_local_source(monkeypatch, tmp_path):
    (tmp_path / "billing").mkdir()
    (tmp_path / "billing" / "plans.md").write_text("# Plans\n\nFree and Pro.")
    monkeypatch.setenv("HELPBOT_DOCS_DIR", str(tmp_path))
    monkeypatch.setenv("HELPBOT_DOCS_BASE_URL", "https://help.example.com/a/")
    [a] = local.fetch_articles()
    assert (a.title, a.section, a.url) == ("Plans", "billing", "https://help.example.com/a/plans")
