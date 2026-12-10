"""Web chat: `python -m helpbot serve`, then open http://127.0.0.1:8000.

POST /api/chat  {"conversation_id": str | null, "message": str}
  -> text/event-stream of JSON events:
     {"type": "start", "conversation_id": ...}
     {"type": "text", "text": ...}            (many)
     {"type": "done", "sources": [...], "refused": bool}
     {"type": "error", "message": ...}

Conversations live in process memory - fine for a pilot on one instance.
Move them to Redis or a database before running several replicas.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import asdict
from pathlib import Path

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .__main__ import INDEX_PATH
from .articles import load_articles
from .bot import Conversation, HelpBot

log = logging.getLogger("helpbot")
app = FastAPI(title="Help-center chatbot")
bot = HelpBot(load_articles(INDEX_PATH))
_conversations: dict[str, tuple[Conversation, threading.Lock]] = {}
_STATIC = Path(__file__).parent / "static"


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


@app.get("/")
def index():
    return FileResponse(_STATIC / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True, "articles": len(bot.articles), "mode": bot.mode}


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


@app.post("/api/chat")
def chat(req: ChatRequest):
    cid = req.conversation_id or uuid.uuid4().hex
    if req.conversation_id and cid not in _conversations:
        raise HTTPException(404, "Unknown conversation - start a new one.")
    conv, lock = _conversations.setdefault(cid, (Conversation(), threading.Lock()))

    def events():
        if not lock.acquire(blocking=False):
            yield _sse({"type": "error", "message": "Still answering your last message."})
            return
        try:
            yield _sse({"type": "start", "conversation_id": cid})
            for ev in bot.stream_reply(conv, req.message):
                if ev["type"] == "done":
                    ev = {**ev, "sources": [asdict(s) for s in ev["sources"]]}
                yield _sse(ev)
        except anthropic.RateLimitError:
            yield _sse({"type": "error", "message": "We're busy right now - please try again in a minute."})
        except anthropic.APIStatusError as e:
            log.error("Claude API error %s (request id %s): %s", e.status_code, e.request_id, e.message)
            yield _sse({"type": "error", "message": "Something went wrong. Please try again."})
        except anthropic.APIConnectionError:
            log.exception("Claude API connection error")
            yield _sse({"type": "error", "message": "Something went wrong. Please try again."})
        except Exception:  # e.g. missing credentials; never leave the browser hanging
            log.exception("Unexpected error answering chat")
            yield _sse({"type": "error", "message": "Something went wrong. Please try again."})
        finally:
            lock.release()

    return StreamingResponse(events(), media_type="text/event-stream")
