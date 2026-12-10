"""CLI: `python -m helpbot sync|chat|serve`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import anthropic

from .articles import load_articles, save_articles
from .sources import SOURCES

INDEX_PATH = Path(os.environ.get("HELPBOT_INDEX", "data/articles.json"))


def cmd_sync(args) -> None:
    articles = SOURCES[args.source]()
    save_articles(articles, INDEX_PATH)
    print(f"Synced {len(articles)} articles from {args.source} -> {INDEX_PATH}")


def cmd_chat(_args) -> None:
    from .bot import Conversation, HelpBot

    bot = HelpBot(load_articles(INDEX_PATH))
    conv = Conversation()
    print(f"Help bot ready ({len(bot.articles)} articles, {bot.mode}). Ctrl-D to quit.\n")
    while True:
        try:
            question = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not question:
            continue
        print("bot> ", end="", flush=True)
        try:
            for event in bot.stream_reply(conv, question):
                if event["type"] == "text":
                    print(event["text"], end="", flush=True)
                else:
                    print()
                    for s in event["sources"]:
                        print(f"  [source] {s.title}" + (f" - {s.url}" if s.url else ""))
            print()
        except anthropic.AuthenticationError:
            sys.exit("\nNo valid Anthropic credentials. Run `ant auth login` or set ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            print("\n[rate limited after retries - try again shortly]")
        except anthropic.APIStatusError as e:
            print(f"\n[API error {e.status_code}: {e.message}] (request id: {e.request_id})")
        except anthropic.APIConnectionError:
            print("\n[network error - check your connection and retry]")


def cmd_serve(args) -> None:
    import uvicorn

    uvicorn.run("helpbot.server:app", host=args.host, port=args.port)


def main() -> None:
    p = argparse.ArgumentParser(prog="helpbot")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="pull articles from the help-desk platform")
    s.add_argument("source", choices=sorted(SOURCES))
    s.set_defaults(func=cmd_sync)
    sub.add_parser("chat", help="chat in the terminal").set_defaults(func=cmd_chat)
    v = sub.add_parser("serve", help="run the web chat")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
