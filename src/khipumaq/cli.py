"""Entry point for the `khipumaq` command.

Imports are deferred to the subcommand that needs them: `codex-hook` must
detach within Codex's one-second hook budget, so it cannot pay for the MCP or
Arango imports it never uses.
"""

import argparse
import json
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(prog="khipumaq")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the read-only MCP server (stdio)")
    ingest = sub.add_parser("ingest", help="ingest sessions (see `khipumaq ingest -h`)", add_help=False)
    ingest.add_argument("rest", nargs=argparse.REMAINDER)
    sub.add_parser("describe", help="print what the store holds")
    claude_ai = sub.add_parser("import-claude-ai", help="add a claude.ai export's conversations.json; never replaces what is stored")
    claude_ai.add_argument("path", type=Path, help="the export's conversations.json")
    claude_ai.add_argument("--dry-run", action="store_true", help="count what would be added without writing")
    claude_ai.add_argument("--exclude-file", type=Path, help="conversation uuids to leave out, one per line (# comments allowed)")
    chatgpt = sub.add_parser("import-chatgpt", help="add one ChatGPT export (conversations.json or its shards); never replaces what is stored")
    chatgpt.add_argument("paths", type=Path, nargs="+", help="the export's conversations.json, or all of its conversations-NNN.json shards")
    chatgpt.add_argument("--export-id", required=True, help="names this export; the same message in two exports is kept twice in raw")
    chatgpt.add_argument("--dry-run", action="store_true", help="count what would be added without writing")
    chatgpt.add_argument("--exclude-file", type=Path, help="conversation ids to leave out, one per line (# comments allowed)")
    sweep = sub.add_parser("sweep", help="ingest this machine's sessions changed since the last sweep")
    sweep.add_argument("--all", action="store_true", help="ignore the last sweep; ingest every session file")
    install = sub.add_parser("install", help="wire hooks and the MCP server on this machine")
    install.add_argument("--no-codex", action="store_true", help="skip the Codex hooks")
    sub.add_parser("uninstall", help="remove khipumaq's hooks and MCP entry")
    health = sub.add_parser("health", help="list the problems the health check recorded (exit 1 if any), or record one")
    health.add_argument("--record", metavar="SOURCE", help="record this machine's result for SOURCE (e.g. backup)")
    health.add_argument("--failed", action="store_true", help="with --record: it failed")
    health.add_argument("--detail", help="with --record: what happened")
    sub.add_parser("codex-hook", help="(run by Codex) detach an ingest of the closing rollout")
    sub.add_parser("claude-hook", help="(run by Claude Code after each turn) detach an ingest of the session")
    args = parser.parse_args(argv)

    if args.command == "serve":
        from khipumaq.mcp_server import mcp

        mcp.run()
        return 0
    if args.command == "ingest":
        from khipumaq.ingest import main as ingest_main

        return ingest_main(args.rest)
    if args.command == "import-claude-ai":
        return _import_claude_ai(args.path, args.dry_run, args.exclude_file)
    if args.command == "import-chatgpt":
        return _import_chatgpt(args.paths, args.export_id, args.dry_run, args.exclude_file)
    if args.command == "describe":
        from khipumaq.db import get_database
        from khipumaq.describe import describe

        print(json.dumps(describe(get_database()), indent=2))
        return 0
    if args.command == "health":
        return _health(args)
    if args.command == "sweep":
        return _sweep(everything=args.all)
    if args.command == "claude-hook":
        from khipumaq.setup import claude_hook

        return claude_hook()
    if args.command == "codex-hook":
        from khipumaq.setup import codex_hook

        return codex_hook()
    if args.command == "install":
        return _install(skip_codex=args.no_codex)
    return _uninstall()


def _exclusions(exclude_file):
    if exclude_file is None:
        return set()
    lines = (line.split("#")[0].strip() for line in exclude_file.read_text().splitlines())
    return {line for line in lines if line}


def _import_chatgpt(paths, export_id, dry_run, exclude_file=None):
    from khipumaq.chatgpt_export import LABEL, ingest_chatgpt
    from khipumaq.db import get_database
    from khipumaq.observability import emit_ingest_event

    result = ingest_chatgpt(get_database(), paths, export_id, dry_run=dry_run, exclude=_exclusions(exclude_file))
    if not dry_run:
        emit_ingest_event(kind="import-chatgpt", label=LABEL, host=None,
                          count=result["episodes"]["new"], source_file=paths[0])
    print(json.dumps(result, indent=2))
    return 0


def _import_claude_ai(path, dry_run, exclude_file=None):
    from khipumaq.claude_ai_export import HOST, LABEL, ingest_claude_ai
    from khipumaq.db import get_database
    from khipumaq.observability import emit_ingest_event

    exclude = set()
    if exclude_file is not None:
        lines = (line.split("#")[0].strip() for line in exclude_file.read_text().splitlines())
        exclude = {line for line in lines if line}
    result = ingest_claude_ai(get_database(), path, dry_run=dry_run, exclude=exclude)
    if not dry_run:
        emit_ingest_event(kind="import-claude-ai", label=LABEL, host=HOST,
                          count=result["episodes"]["new"], source_file=path)
    print(json.dumps(result, indent=2))
    return 0


SWEEP_STATE = Path.home() / ".local" / "state" / "khipumaq" / "last-sweep"
SWEEP_MARGIN = 86400  # re-read a day before the last sweep: sessions still open then


def _sweep(everything):
    """Ingest session files modified since the last successful sweep, so a
    failed hook is caught the next time this runs (spec D4 layer 2). The first
    run, or --all, reads everything still on disk."""
    import socket
    import time

    from khipumaq.db import get_database
    from khipumaq.ingest import read_machine_id, sweep
    from khipumaq.observability import emit_ingest_event
    from khipumaq.setup import codex_home

    started = time.time()
    since = None
    if not everything and SWEEP_STATE.exists():
        since = float(SWEEP_STATE.read_text()) - SWEEP_MARGIN
    host, claude_root = socket.gethostname(), Path.home() / ".claude" / "projects"
    result = sweep(get_database(), claude_root, codex_home() / "sessions", since=since,
                   host=host, machine_id=read_machine_id())
    for kind, root in (("claude", claude_root), ("codex", codex_home() / "sessions")):
        files, count = result[kind]
        emit_ingest_event(kind=f"sweep-{kind}", label=None, host=host, count=count, source_file=root)
        print(f"sweep: {kind}: {count} episodes from {files} files under {root}")
    from khipumaq.grok import grok_sweep

    grok_root = Path.home() / ".grok" / "sessions"
    sessions, count = grok_sweep(get_database(), grok_root, since=since, host=host, machine_id=read_machine_id())
    emit_ingest_event(kind="sweep-grok", label=None, host=host, count=count, source_file=grok_root)
    print(f"sweep: grok: {count} episodes from {sessions} sessions under {grok_root}")
    from khipumaq.gemini import gemini_sweep

    gemini_root = Path.home() / ".gemini" / "tmp"
    files, count = gemini_sweep(get_database(), gemini_root, since=since, host=host, machine_id=read_machine_id())
    emit_ingest_event(kind="sweep-gemini", label=None, host=host, count=count, source_file=gemini_root)
    print(f"sweep: gemini: {count} episodes from {files} files under {gemini_root}")
    from khipumaq.antigravity import antigravity_sweep

    agy_root = Path.home() / ".gemini" / "antigravity-cli"
    conversations, count = antigravity_sweep(get_database(), agy_root, since=since, host=host, machine_id=read_machine_id())
    emit_ingest_event(kind="sweep-antigravity", label=None, host=host, count=count, source_file=agy_root)
    print(f"sweep: antigravity: {count} episodes from {conversations} conversations under {agy_root}")
    windows = _sweep_windows(get_database(), since, host) or {}
    SWEEP_STATE.parent.mkdir(parents=True, exist_ok=True)
    SWEEP_STATE.write_text(str(started))
    from khipumaq import wsl

    sources = [("claude", [claude_root], str), ("codex", [codex_home() / "sessions"], str), ("grok", [grok_root], str),
               ("gemini", [gemini_root], str), ("antigravity", [agy_root], str)]
    _check_health(get_database(), host, started, sources + [(n, r, wsl.windows_path) for n, r in windows.items()])
    return 0


def _check_health(db, host, started, sources):
    """Was the newest file of each source read? Recorded for every machine's
    startup sentence, and printed to the sweep's log."""
    from khipumaq import health

    for name, roots, canonical in sources:
        doc = health.check_source(db, host, name, roots, before=started, canonical=canonical)
        if doc is not None:
            print(f"health: {name}: {'ok' if doc['ok'] else 'NOT READ: ' + doc['detail']}")
    health.record(db, host, "sweep", True)


def _health(args):
    import socket

    from khipumaq import health
    from khipumaq.db import get_database

    db = get_database()
    if args.record:
        health.record(db, socket.gethostname(), args.record, not args.failed, args.detail)
        return 0
    found = health.problems(db)
    for problem in found:
        print(problem)
    if not found:
        print("khipumaq: no problems recorded")
    return 1 if found else 0


def _sweep_windows(db, since, host):
    """On WSL, also sweep the Windows user's Claude Code, Cowork, and Codex
    transcripts: Windows runs no hooks of ours, so this is their only path in."""
    from khipumaq import wsl
    from khipumaq.ingest import sweep
    from khipumaq.observability import emit_ingest_event

    from khipumaq import health

    profile = wsl.windows_profile()
    if profile is None:
        if wsl.on_wsl():  # from late September to 2026-12-16 this was silent, and Windows went unswept
            detail = ("skipped: this is WSL but the Windows user profile could not be found "
                      f"(cmd.exe tried: {wsl.windows_exe("cmd.exe")})")
            print(f"sweep: windows: {detail}")
            health.record(db, host, "windows", False, detail)
        return {}
    health.record(db, host, "windows", True)
    machine_id = wsl.windows_machine_id()
    totals, roots = {}, {}
    for claude_root, codex_root, label in wsl.sources(profile):
        result = sweep(db, claude_root, codex_root, since=since, host=host, machine_id=machine_id,
                       canonical=wsl.windows_path, label=label)
        for kind, (files, count) in result.items():
            name = label or f"windows-{kind}"
            roots.setdefault(name, []).append(claude_root if kind == "claude" else codex_root)
            f0, c0 = totals.get(name, (0, 0))
            totals[name] = (f0 + files, c0 + count)
    for name, (files, count) in totals.items():
        emit_ingest_event(kind=f"sweep-{name}", label=None, host=host, count=count,
                          source_file=wsl.windows_path(profile))
        print(f"sweep: {name}: {count} episodes from {files} files under {wsl.windows_path(profile)}")
    return roots


def _claude_paths():
    home = Path.home()
    return home / ".claude" / "settings.json", home / ".claude.json"


def _install(skip_codex):
    from khipumaq import setup
    from khipumaq.db import config_path

    status = 0
    setup.install_claude(*_claude_paths())
    print("khipumaq: Claude Code SessionEnd hook and MCP server installed.")
    if skip_codex:
        pass
    elif not setup.codex_home().is_dir():
        print(f"khipumaq: no Codex home at {setup.codex_home()}; Codex hooks skipped.")
    elif (codex_bin := setup.codex_binary()) is None:
        print("khipumaq: codex binary not found (set CODEX_BIN); Codex hooks skipped.", file=sys.stderr)
    else:
        try:
            setup.install_codex(setup.codex_home(), codex_bin)
            print("khipumaq: Codex SessionEnd/SubagentStop hooks installed and trusted; MCP server registered.")
        except RuntimeError as exc:
            # The hooks are written but untrusted, so Codex will not run them.
            print(f"khipumaq: Codex hooks NOT trusted: {exc}", file=sys.stderr)
            status = 1
    from khipumaq.wsl import windows_path, windows_profile

    if (profile := windows_profile()) is not None:
        for path in setup.install_windows_clients(profile):
            print(f"khipumaq: MCP server registered for Windows in {windows_path(path)} (via wsl.exe).")
    if setup.has_systemd_user():
        setup.install_timer()
        print("khipumaq: nightly sweep timer enabled (systemctl --user status khipumaq-sweep.timer).")
    else:
        print("khipumaq: no systemd user session; schedule `khipumaq sweep` yourself.", file=sys.stderr)
    try:
        print(f"khipumaq: database config: {config_path()}")
    except FileNotFoundError as exc:
        print(f"khipumaq: {exc}\n          Hooks and server will fail until it exists.", file=sys.stderr)
        status = 1
    else:
        status = _ensure_store() or status
    print("khipumaq: restart Claude Code for the MCP server to load.")
    return status


def _ensure_store():
    """Create the episodes collection and its search view on a fresh database;
    an existing store is left as it is."""
    from khipumaq.db import get_database
    from khipumaq.index import EPISODES, ensure_index, ensure_thread_index

    try:
        db = get_database()
        if db.has_collection(EPISODES):
            ensure_thread_index(db)
            print(f"khipumaq: store reachable, {db.collection(EPISODES).count():,} episodes.")
        else:
            ensure_index(db)
            print("khipumaq: store created (episodes collection and search view).")
    except Exception as exc:  # noqa: BLE001 — any failure here is worth naming
        print(f"khipumaq: database unreachable ({type(exc).__name__}: {exc}).", file=sys.stderr)
        return 1
    return 0


def _uninstall():
    from khipumaq import setup

    setup.uninstall_claude(*_claude_paths())
    setup.uninstall_codex(setup.codex_home())
    setup.uninstall_timer()
    from khipumaq.wsl import windows_profile

    if (profile := windows_profile()) is not None:
        setup.uninstall_windows_clients(profile)
    print("khipumaq: hooks, MCP entry, and sweep timer removed. The store is untouched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
