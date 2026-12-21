"""Start the demo service.

    uv run --env-file .env python -m service --local        # this machine only, no shared secret

Deployed, it reads everything from the environment:

    LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_TEMPERATURE   the model, as for the CLI
    PHARMACY_DUCKDB_PATH                                    the warehouse file (marts)
    DEMO_SHARED_SECRET                                      what the front door sends in X-Demo-Secret
    PORT                                                    default 8080
    DEMO_TOKEN_BUDGET, DEMO_DEADLINE_SECONDS, DEMO_MAX_CONCURRENT, DEMO_MAX_QUESTION_CHARS   optional
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from agent.__main__ import DEFAULT_DB
from agent.llm import LLMError, OpenAICompatClient
from agent.schema import load_card
from service.app import make_server
from service.core import Settings

MIN_SECRET_CHARS = 32


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--local", action="store_true", help="listen on 127.0.0.1 only and do not ask for the shared secret")
    args = parser.parse_args(argv)

    secret = env.get("DEMO_SHARED_SECRET") or None
    if args.local:
        host, secret = "127.0.0.1", None
    elif secret is None or len(secret) < MIN_SECRET_CHARS:
        print(f"error: set DEMO_SHARED_SECRET (at least {MIN_SECRET_CHARS} characters), or pass --local.", file=sys.stderr)
        return 2
    else:
        host = "0.0.0.0"  # noqa: S104 - inside a container, behind the front door

    db_path = Path(env.get("PHARMACY_DUCKDB_PATH") or DEFAULT_DB)
    if not db_path.is_file():
        print(f"error: warehouse file not found: {db_path}", file=sys.stderr)
        return 2
    deadline = float(env.get("DEMO_DEADLINE_SECONDS") or 60)
    try:
        client = OpenAICompatClient.from_env(env, timeout=deadline, max_retries=1)
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    settings = Settings(
        db_path=db_path,
        card=load_card(),
        max_question_chars=int(env.get("DEMO_MAX_QUESTION_CHARS") or 300),
        token_budget=int(env.get("DEMO_TOKEN_BUDGET") or 60_000),
        deadline_seconds=deadline,
    )
    port = int(env.get("PORT") or 8080)
    server = make_server(
        (host, port),
        client=client,
        settings=settings,
        shared_secret=secret,
        max_concurrent=int(env.get("DEMO_MAX_CONCURRENT") or 2),
    )
    print(f"demo service on http://{host}:{port} (model {client.model}, {'local, no secret' if secret is None else 'secret required'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
