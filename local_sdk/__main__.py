"""Command-line interface for ``python -m local_sdk``."""

import argparse
import sys
from typing import List, Optional

from local_sdk.client import Client, ClientError
from local_sdk.models import list_models


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m local_sdk",
        description="CLI for local OpenAI-compatible inference servers.",
    )
    parser.add_argument("--base-url", default=None, help="Override LOCAL_SDK_BASE_URL.")
    parser.add_argument("--api-key", default=None, help="Override LOCAL_SDK_API_KEY.")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health", help="Check server health and target URL.")
    sub.add_parser("models", help="List live server models and local registry entries.")

    chat_p = sub.add_parser("chat", help="Send a prompt and stream the response.")
    chat_p.add_argument("prompt", help="User prompt to send.")
    chat_p.add_argument("-m", "--model", default=None, help="Model name or alias.")
    chat_p.add_argument("-s", "--system", default=None, help="Optional system prompt.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Run the ``local_sdk`` CLI and return a process exit code."""
    args = _build_parser().parse_args(argv)
    client = Client(base_url=args.base_url, api_key=args.api_key)

    try:
        if args.command == "health":
            ok = client.health()
            status = "ok" if ok else "unreachable"
            print(f"{client.base_url}: {status}")
            return 0 if ok else 1

        if args.command == "models":
            print(f"Target: {client.base_url}")
            live = [m.get("id", "") for m in client.list_models()]
            print("Server models:", ", ".join(live) if live else "(none)")
            registered = [f"{s.name} ({', '.join(s.tags)})" for s in list_models()]
            print("Registry:", "; ".join(registered))
            return 0

        if args.command == "chat":
            kwargs = {}
            if args.model:
                kwargs["model"] = args.model
            if args.system:
                kwargs["system"] = args.system
            for delta in client.stream(args.prompt, **kwargs):
                print(delta, end="", flush=True)
            print()
            return 0
    except ClientError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())