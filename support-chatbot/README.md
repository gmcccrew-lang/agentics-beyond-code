# Help-center support chatbot

A customer-facing chatbot that answers questions from your help-center articles, with sources, using the Claude API (Claude Haiku 5.5 by default).

```
help-desk API ──sync──▶ data/articles.json ──▶ HelpBot ──▶ Claude (Messages API, streaming)
 (Zendesk / Intercom /                          │                 │
  local folder)                                 ▼                 ▼
                                   terminal chat / web chat   answer + citations
```

## How it works

- **Sync:** `python -m helpbot sync <source>` pulls your published articles, converts the HTML to plain text, and writes a sorted JSON index.
- **Grounding:** articles are sent to Claude as `document` blocks with **citations** turned on. The bot answers only from them and lists the articles it quoted. When the docs don't cover a question, it says so and points the customer to your support contact.
- **Whole help center in context:** small and mid-sized help centers fit comfortably in the prompt. The bot attaches every article once, at the start of a conversation, and **prompt-caches** that prefix (1-hour TTL). Every conversation starts with the same prefix, so customers share the cache: after the first request, the articles bill at cache-read rates.
- **Retrieval fallback:** above `HELPBOT_FULL_CORPUS_CHARS`, the bot switches to a built-in BM25 search. Each turn then attaches only the top matches it hasn't already sent.
- **Safety net:** if the model declines a request on policy grounds, the customer gets a polite handoff message. On models that support it (Opus 5.5, Sonnet 5.5, and others; not Haiku 5.5), requests also opt into server-side **refusal fallbacks** (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`), so the API first retries on a fallback model.
- **History is append-only.** Earlier turns are never edited, which keeps the cache warm and satisfies the preserved-thinking checks on current Claude models.

## Setup

```bash
cd support-chatbot
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env    # then edit; load it with your tool of choice, e.g. `set -a; . ./.env; set +a`
```

Credentials: on your own machine, sign in with `ant auth login` (a Claude Console account; no key to manage), or set `ANTHROPIC_API_KEY`. On a server, use an API key.

> If Claude Code warns that its own `/login` is expiring or has ended, run `/login` before going on. Otherwise Claude Code can switch to the `ant auth login` sign-in without asking, which sends the conversation so far to that Console organization and bills it there.

### 1. Sync your articles

| Platform | Command | Settings |
|---|---|---|
| Zendesk Guide | `python -m helpbot sync zendesk` | `ZENDESK_SUBDOMAIN`, optional `ZENDESK_LOCALE`. Restricted help centers also need `ZENDESK_EMAIL` and `ZENDESK_API_TOKEN` |
| Intercom | `python -m helpbot sync intercom` | `INTERCOM_ACCESS_TOKEN`, optional `INTERCOM_API_BASE` (EU/AU) |
| Exported files | `python -m helpbot sync local` | `HELPBOT_DOCS_DIR` (.md/.txt/.html), optional `HELPBOT_DOCS_BASE_URL` |

To try it with no help-desk access, run `HELPBOT_DOCS_DIR=sample_docs python -m helpbot sync local` to load four demo articles.

Run the sync again whenever articles change, for example nightly from cron or CI. To add another platform (Freshdesk, HelpScout, …), write a `fetch_articles()` in `helpbot/sources/` and register it in `helpbot/sources/__init__.py`.

### 2. Chat

```bash
python -m helpbot chat       # terminal
python -m helpbot serve      # web chat at http://127.0.0.1:8000
```

The web server exposes `POST /api/chat`, which returns Server-Sent Events, so you can embed it in your own widget. `/healthz` reports the article count and mode.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `HELPBOT_PRODUCT_NAME` | `our product` | Used in the system prompt |
| `HELPBOT_SUPPORT_CONTACT` | generic | Where the bot sends customers it can't help, e.g. a ticket-form URL |
| `HELPBOT_MODEL` | `claude-haiku-5-5` | Cheapest option. Switch to `claude-sonnet-5-5` or `claude-opus-5-5` if answers on your real questions aren't good enough |
| `HELPBOT_EFFORT` | `medium` | `low` is faster and cheaper for simple FAQ traffic. Measure answer quality before changing it |
| `HELPBOT_FULL_CORPUS_CHARS` | `250000` on Haiku, `1500000` otherwise | Above this, switch to retrieval mode. Haiku 5.5 charges 5x more once a prompt passes 100K tokens, so its default keeps prompts well below that |
| `HELPBOT_TOP_K` | `8` | Articles per turn in retrieval mode |

## Tests

```bash
pytest
```

The tests use a fake client and make no API calls. They cover the request shape (documents, cache breakpoints, fallbacks only where supported), the append-only history, rollback on refusals and errors, citation-to-article mapping, and retrieval.

## Before production

- **Conversation storage:** conversations live in process memory. Move them to Redis or a database before running more than one instance, and add a time-to-live.
- **Abuse controls:** add rate limiting per IP or session in front of `/api/chat`, and authentication if the widget is only for signed-in customers.
- **Evaluation:** collect 30–50 real customer questions with expected answers and score the bot before and after any prompt, effort, or model change.
- **Logging:** log `message.usage` (including `cache_read_input_tokens`) and the request ID for every reply so you can track cost, cache hit rate, and failures.
