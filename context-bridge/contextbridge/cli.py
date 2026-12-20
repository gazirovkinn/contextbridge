"""`cb` command line.

Own commands: serve, ask, consent list|approve|deny, agent-card.
Lazily dispatched (module owned by another builder; prints "not built yet" while missing):
  build-card -> contextbridge.builder.main(argv)
  brain -> contextbridge.brain.cli.main(argv)      join -> contextbridge.rooms.runner.main(argv)
  negotiate, demo -> contextbridge.negotiation.orchestrator.main(argv)   (demo gets argv ["--demo", ...])
  web -> contextbridge.web_server.main(argv)
  eval -> eval/run_all.py (run as a script with argv)
"""
from __future__ import annotations

import argparse
import importlib
import json
import runpy
import sys
from pathlib import Path

from .card import PROJECT_DIR

LAZY = {
    "build-card": "contextbridge.builder",
    "negotiate": "contextbridge.negotiation.orchestrator",
    "demo": "contextbridge.negotiation.orchestrator",
    "web": "contextbridge.web_server",
    "room": "contextbridge.negotiation.room",
    "brain": "contextbridge.brain.cli",
    "join": "contextbridge.rooms.runner",
}
USAGE = """usage: cb <command> [options]

commands:
  serve        run the MCP server of one persona (stdio, or --http PORT)
  ask          ask a persona's agent one question (prints the Answer JSON)
  consent      list | approve | deny disclosure requests (owner side, local only)
  peer         add | list | remove HTTP bearer tokens of peers (owner side, local only)
  agent-card   write/print the A2A agent card of a persona
  build-card   build a Context Card from sources          (B2)
  negotiate    run a negotiation between two agents       (B3)
  demo         demo run                                   (B3)
  room         rank all candidates for one person (cb room --me <id>)   (C3)
  brain        the local second brain: build | snapshot | check | init | ingest | interview | status | private | search | ask | get | card | serve   (E1)
  join         join a room as a headless participant      (E2)
  web          local web demo on 127.0.0.1:8765           (B3)
  eval         run the evaluation                         (B4)
"""


def _lazy(cmd: str, argv: list[str]) -> int:
    mod_name = LAZY[cmd]
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name and (mod_name == e.name or mod_name.startswith(e.name + ".")):
            print(f"cb {cmd}: not built yet ({mod_name} is missing)")
            return 2
        raise
    if not hasattr(mod, "main"):
        print(f"cb {cmd}: not built yet ({mod_name}.main is missing)")
        return 2
    if cmd == "demo":
        argv = ["--demo", *argv]
    rc = mod.main(argv)
    return int(rc or 0)


def _eval(argv: list[str]) -> int:
    script = PROJECT_DIR / "eval" / "run_all.py"
    if not script.exists():
        print("cb eval: not built yet (eval/run_all.py is missing)")
        return 2
    old = sys.argv
    sys.argv = [str(script), *argv]
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as e:
        return int(e.code or 0) if not isinstance(e.code, str) else 1
    finally:
        sys.argv = old
    return 0


def _backend(name: str, model: str | None):
    from .backends import get_backend
    return get_backend(name, **({"model": model} if model else {}))


def cmd_ask(argv: list[str]) -> int:
    from .agent import load_agent
    ap = argparse.ArgumentParser(prog="cb ask")
    ap.add_argument("--persona", required=True)
    ap.add_argument("--question", required=True)
    ap.add_argument("--requester", default="public", help="e.g. agent:jonas")
    ap.add_argument("--backend", default="mock")
    ap.add_argument("--model", default=None)
    ap.add_argument("--enforcement", default="view", choices=["view", "prompt_only"],
                    help="prompt_only is the evaluation control mode, never use it for real")
    ap.add_argument("--state-dir", default=None)
    a = ap.parse_args(argv)
    agent = load_agent(a.persona, _backend(a.backend, a.model), a.state_dir, enforcement=a.enforcement)
    print(json.dumps(agent.ask(a.question, a.requester), ensure_ascii=False, indent=2))
    return 0


def cmd_consent(argv: list[str]) -> int:
    from . import consent
    from .card import find_persona_card, load_card
    ap = argparse.ArgumentParser(prog="cb consent")
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("list", "approve", "deny"):
        p = sub.add_parser(name)
        p.add_argument("--owner", required=True, help="persona id of the owner")
        p.add_argument("--state-dir", default=None)
        if name == "list":
            p.add_argument("--status", default=None, choices=list(consent.STATUSES))
        else:
            p.add_argument("--request", required=True, help="request_id")
        if name != "list":
            p.add_argument("--items", nargs="*", default=None,
                           help=f"{name} only these item ids; the other pending ids stay pending (default: all)")
        if name == "approve":
            p.add_argument("--ttl", type=int, default=consent.DEFAULT_GRANT_TTL, help="grant lifetime, seconds")
    a = ap.parse_args(argv)
    state = Path(a.state_dir) if a.state_dir else PROJECT_DIR / "state"
    if a.action == "list":
        out = consent.list_requests(state, a.owner, a.status, with_items=True)
    elif a.action == "approve":
        card = load_card(find_persona_card(a.owner))
        try:
            out = consent.approve(state, a.owner, a.request, card, a.items, a.ttl)
        except KeyError:
            print(f"cb consent: no request {a.request!r} for owner {a.owner!r}", file=sys.stderr)
            return 2
    else:
        try:
            out = consent.deny(state, a.owner, a.request, a.items)
        except KeyError:
            print(f"cb consent: no request {a.request!r} for owner {a.owner!r}", file=sys.stderr)
            return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_peer(argv: list[str]) -> int:
    """cb peer add <audience> --owner X   prints the token ONCE; only its sha256 is stored in state/<owner>/peers.json
    cb peer list --owner X | cb peer remove <audience|peer_id> --owner X"""
    from .consent import PeerStore
    ap = argparse.ArgumentParser(prog="cb peer")
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("add", "list", "remove"):
        p = sub.add_parser(name)
        p.add_argument("--owner", required=True, help="persona id of the owner")
        p.add_argument("--state-dir", default=None)
        if name != "list":
            p.add_argument("audience", help="agent:<id> | service:<id> (remove: also a peer_id)")
    a = ap.parse_args(argv)
    store = PeerStore(Path(a.state_dir) if a.state_dir else PROJECT_DIR / "state", a.owner)
    if a.action == "add":
        try:
            token = store.add(a.audience)
        except ValueError as e:
            print(f"cb peer: {e}", file=sys.stderr)
            return 2
        print(token)
        print("(shown once; only its hash is stored. Send it as 'Authorization: Bearer <token>')", file=sys.stderr)
    elif a.action == "list":
        print(json.dumps(store.list(), ensure_ascii=False, indent=2))
    else:
        n = store.remove(a.audience)
        print(json.dumps({"removed": n}))
        return 0 if n else 1
    return 0


def cmd_agent_card(argv: list[str]) -> int:
    from .a2a import agent_card, write_agent_card
    from .card import find_persona_card, load_card
    from .policy import public_view
    ap = argparse.ArgumentParser(prog="cb agent-card")
    ap.add_argument("--persona", required=True)
    ap.add_argument("--out", default=None, help="write here (default: print); use 'persona' for "
                                                "personas/<id>/agent-card.json")
    ap.add_argument("--url", default=None, help="MCP endpoint URL (default http://127.0.0.1:8799/mcp)")
    ap.add_argument("--public-url", default=None, metavar="https://HOST",
                    help="public https address of the tunnel (same value as cb serve --public-url)")
    a = ap.parse_args(argv)
    if a.public_url:
        from .mcp_server import parse_public_url
        try:
            a.url = parse_public_url(a.public_url)[1]
        except ValueError as e:
            print(f"cb agent-card: {e}", file=sys.stderr)
            return 2
    path = find_persona_card(a.persona)
    view = public_view(load_card(path))
    if a.out:
        out = path.parent / "agent-card.json" if a.out == "persona" else Path(a.out)
        write_agent_card(view, out, a.url)
        print(f"wrote {out}")
    else:
        print(json.dumps(agent_card(view, a.url), ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        from .mcp_server import main as serve_main
        return serve_main(rest)
    if cmd == "ask":
        return cmd_ask(rest)
    if cmd == "consent":
        return cmd_consent(rest)
    if cmd == "agent-card":
        return cmd_agent_card(rest)
    if cmd == "peer":
        return cmd_peer(rest)
    if cmd == "eval":
        return _eval(rest)
    if cmd in LAZY:
        return _lazy(cmd, rest)
    print(f"cb: unknown command {cmd!r}\n\n{USAGE}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
