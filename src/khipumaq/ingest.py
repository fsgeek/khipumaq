import base64
import hashlib
import json
import os
import re
import socket
from pathlib import Path

from arango.exceptions import CollectionCreateError

from khipumaq.index import EPISODES, RAW
from khipumaq.observability import emit_ingest_event
from khipumaq.schema import flatten_state

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# Existing labels that differ from the project directory name (spec D3).
_LABEL_OVERRIDES = {"yanantin": "yanantin_construction"}



# Claude Code marks pasted text since 2026-09-20 (<pasted_content id="X">...</pasted_content id="X">).
_PASTE = re.compile(r'<pasted_content id="([^"]*)">.*?</pasted_content id="\1">', re.S)


def with_typed(episode):
    """Add `user_typed` (the prompt with marked pastes removed) and `has_paste`
    when the prompt holds a marked paste, so search can tell what the user typed
    from what they pasted from another model (fsgeek.ca's steward, 2026-12-21:
    a ChatGPT review came back as Tony's words). Returns the episode."""
    text = episode.get("user_message")
    if text and "<pasted_content" in text:
        typed = _PASTE.sub("", text)
        if typed != text:
            episode["user_typed"], episode["has_paste"] = typed, True
    return episode


def backfill_typed(db):
    """Add user_typed to stored episodes whose prompt holds a marked paste.
    Returns how many were updated."""
    col, n = db.collection(EPISODES), 0
    for doc in db.aql.execute("FOR e IN @@c FILTER CONTAINS(e.user_message, '<pasted_content') "
                              "RETURN {_key: e._key, user_message: e.user_message, has_paste: e.has_paste}",
                              bind_vars={"@c": EPISODES}):
        if not doc.get("has_paste") and "user_typed" in with_typed(doc):
            col.update({"_key": doc["_key"], "user_typed": doc["user_typed"], "has_paste": True})
            n += 1
    return n

def label_from_project_dir(name):
    """Derive the experiment label from a `~/.claude/projects/<name>` directory
    name. Strips the projects prefix, folds worktree dirs into their project,
    maps scratchpad-launched dirs to the project they were launched from, and
    normalizes dots to dashes so `wamason.com` and `wamason-com` agree.
    Windows keeps projects under `source\\repos` (Visual Studio) or
    `Documents\\Claude\\Projects` (Claude Desktop); Cowork runs each task in a
    directory of its own, and the Codex app in a dated scratch directory."""
    if "-local-agent-mode-sessions-" in name:
        return "cowork"
    # A Python tempfile folder (/tmp/tmpXXXXXXXX) says nothing about the
    # project; one label for all of them, not one "project" per folder.
    if re.match(r"-tmp-tmp[A-Za-z0-9_-]{8}(-|$)", name):
        return "tmp"
    if re.search(r"-Documents-Codex-\d{4}-\d{2}-\d{2}(-|$)", name):
        return "codex"
    m = re.search(r"-(?:projects|source-repos|Documents-Claude-Projects)-(.+)$", name)
    if m:
        rest = m.group(1)
        rest = re.split(rf"-{_UUID}", rest)[0]  # scratchpad dirs
        rest = re.split(r"-+\.?(?:claude-)?worktrees-", rest)[0]  # worktrees
        rest = rest.replace(".", "-")
        return _LABEL_OVERRIDES.get(rest, rest)
    m = re.match(r"-home-[^-]+(.*)$", name)
    if m:
        rest = m.group(1).strip("-.").replace(".", "-")
        return f"home-{rest}" if rest else "home"
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def label_from_path(path):
    """Label for a working-directory path (a Codex rollout's `cwd`, Claude's
    CLAUDE_PROJECT_DIR), by the same rule as the project directory name:
    Claude Code names `~/.claude/projects/<name>` by replacing every
    non-alphanumeric character in the path with a dash.

    A real path still has its separators, so a directory below a project folds
    into the project: `…/projects/cpsc416/tmp/capstone/<student>` is
    `cpsc416`, not one label per student. The full path stays on the episode
    (`codex.cwd`). An encoded project directory name has lost its separators,
    so `label_from_project_dir` cannot do the same.

    A project directory that is now a symlink was renamed: label by its
    target, so re-ingesting an old rollout keeps the project's current name."""
    path = str(path).replace("\\", "/")
    m = re.match(r"(.*/(?:projects|source/repos|Documents/Claude/Projects)/[^/]+)", path)
    root = m.group(1) if m else path
    if os.path.islink(root):
        root = os.path.realpath(root)
    return label_from_project_dir(re.sub(r"[^A-Za-z0-9]", "-", root))


def record_to_episode(record, source_file):
    """Transform one taste_open cycle record into an episode document that carries
    BOTH sides of the conversation and the flattened state."""
    state = record.get("state") or {}
    raw = record.get("raw_output")
    response = raw.get("response") if isinstance(raw, dict) else None
    if not response:
        response = record.get("response_text", "")

    cycle = record["cycle"]
    return {
        "_key": f"{cycle:06d}",
        "cycle": cycle,
        "ts": record.get("timestamp"),
        "model": record.get("model"),
        "experiment_label": record.get("experiment_label"),
        "source_file": source_file,
        "user_message": record.get("user_message", "") or "",
        "response": response or "",
        "state": state,
        # exclude _activity_log (tool-trace) — it echoes the instance's own
        # queries and would confound recall if indexed as state.
        "state_text": flatten_state(
            {k: v for k, v in state.items() if k != "_activity_log"}
        ),
        "activity_log": state.get("_activity_log", []),
    }


def _turn_text(content):
    """Extract plain text from a message turn whose content is either a string or
    a list of Anthropic content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def gateway_record_to_episode(record, seq, source_file):
    """Transform one pichay gateway `request_metrics` event into an episode. The
    exchange's `user_message` is the LAST user turn in `messages_full` (the prompt
    this turn answered); `response` is `response_text` — the words pichay now
    captures instead of dropping. Claude Code has no authored state, so state is
    empty. Keyed by session+seq since there is no global cycle counter."""
    session = record.get("session_id") or "unknown"
    messages = record.get("messages_full") or []
    user_message = ""
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            user_message = _turn_text(m.get("content"))
            break
    return {
        "_key": f"{session}-{seq:04d}",
        "cycle": seq,
        "session_id": session,
        "ts": record.get("timestamp"),
        "model": record.get("model"),
        "experiment_label": "claude_code",
        "source_file": source_file,
        "user_message": user_message,
        "response": record.get("response_text", "") or "",
        "state": {},
        "state_text": "",
        "activity_log": [],
        "messages_full": messages,
    }


def read_machine_id(path=Path("/etc/machine-id")):
    """The 32-hex machine id, un-hyphenated, matching the existing episodes."""
    return path.read_text(encoding="utf-8").strip()


# User-type records Claude Code writes that are not a prompt (amendment A21):
# harness output wrapped in these tags. What the person typed stays, including
# `<command-name>` (a slash command), `<bash-input>`, and pasted content.
_CLAUDE_INJECTED_TAGS = {
    "system-reminder", "local-command-caveat", "local-command-stdout",
    "local-command-stderr", "bash-stdout", "bash-stderr", "task-notification",
}
_CLAUDE_INJECTED_PREFIXES = ("This session is being continued from a previous conversation",)


def _claude_prompt(rec, msg):
    """The prompt text of a `type: user` record, or None when the record is not
    one. Tool results are `type: user` too, and carry no text blocks; before
    A21 they overwrote the prompt with "" and 70% of Claude episodes lost it.
    `isMeta` records and compaction summaries are the harness speaking."""
    if rec.get("isMeta") or rec.get("isCompactSummary"):
        return None
    text = _turn_text(msg.get("content"))
    t = text.lstrip()
    if not t or t.startswith(_CLAUDE_INJECTED_PREFIXES):
        return None
    m = re.match(r"<([A-Za-z_-]+)", t)
    if m and m.group(1) in _CLAUDE_INJECTED_TAGS:
        return None
    return text


def claude_session_to_episodes(path, experiment_label, host=None, machine_id=None, canonical=str):
    """Yield one episode per assistant turn in a Claude Code project JSONL.

    Each line is one event; `type` is `user`/`assistant`/etc. An episode pairs an
    assistant turn (`response`) with the most recent preceding user turn
    (`user_message`), mirroring the gateway mapper. Claude Code has no authored
    state, so state is empty. Keyed by the assistant uuid alone (amendment A4):
    fork/resume copies a session's history into a new file under a new
    sessionId but keeps the uuid, so the uuid is the identity of the message.
    `experiment_label` is caller-supplied so a project's construction history
    partitions distinctly from pichay-captured `claude_code` traffic. `host` and
    `machine_id` are the machine of origin (spec D3); the caller supplies them
    because a staged copy on another machine must not claim to be local, and
    `canonical` maps the path read to the path on that machine (a Windows file
    read through WSL's /mnt/c is recorded as C:\\...)."""
    session = "unknown"
    last_user = ""
    last_user_ts = None
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            rtype = rec.get("type")
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            session = rec.get("sessionId") or session
            if rtype == "user":
                text = _claude_prompt(rec, msg)
                if text is not None:
                    last_user, last_user_ts = text, rec.get("timestamp")
                continue
            if rtype != "assistant":
                continue
            response = _turn_text(msg.get("content"))
            if not response.strip():
                continue  # tool-use-only turn with no prose; skip
            uuid = rec.get("uuid") or ""
            yield {
                "_key": uuid,
                "session_id": session,
                "ts": rec.get("timestamp"),
                "model": msg.get("model"),
                "experiment_label": experiment_label,
                "source_file": canonical(path),
                "user_message": last_user,
                "user_ts": last_user_ts,
                "response": response,
                "state": {},
                "state_text": "",
                "activity_log": [],
                "host": host,
                "machine_id": machine_id,
                "agent_id": rec.get("agentId"),
            }


def claude_session_files(path):
    """A Claude Code session is its project JSONL plus any subagent transcripts
    under `<session-uuid>/subagents/*.jsonl` beside it (spec D3)."""
    path = Path(path)
    subagents = path.with_suffix("") / "subagents"
    return [path] + sorted(subagents.glob("*.jsonl"))


def raw_key(host, source, n):
    """The `raw` key of line `n` of `source` as read on `host`."""
    return hashlib.sha256(f"{host}\0{source}\0{n}".encode()).hexdigest()[:32]


def raw_documents(path, kind, host=None, machine_id=None, canonical=str, whole=False):
    """Every complete line of a source file, verbatim, one document each
    (A27). Episodes keep the prose; this keeps everything else too: usage,
    tool calls and results, tool-only turns, every Codex event. Split on
    bytes, so the file rebuilds exactly from the lines in order; a last line
    with no newline is still being written and waits for the next pass,
    unless the file is `whole` (written at once, like a JSON document): then
    it is kept, marked `newline: False`. A line that is not UTF-8 is kept as
    base64, not dropped."""
    source = canonical(path)
    parts = Path(path).read_bytes().split(b"\n")
    last = parts.pop()  # b"" after a final newline, else the unfinished line
    if whole and last:
        parts.append(last)
    for n, line in enumerate(parts):
        doc = {
            "_key": raw_key(host, source, n),
            "kind": kind,
            "host": host,
            "machine_id": machine_id,
            "source_file": source,
            "line": n,
        }
        try:
            doc["text"] = line.decode("utf-8")
        except UnicodeDecodeError:
            doc["b64"] = base64.b64encode(line).decode("ascii")
        if whole and last and n == len(parts) - 1:
            doc["newline"] = False
        yield doc


def ingest_raw(db, path, kind, dry_run=False, host=None, machine_id=None, canonical=str, whole=False):
    """Store `raw_documents` for one file, replacing any earlier copy of the
    same lines (a resumed session re-ingests its whole file). `raw` is not in
    the search view: how a turn was produced is not what was said (A27).
    Returns the line count."""
    docs = list(raw_documents(path, kind, host=host, machine_id=machine_id, canonical=canonical, whole=whole))
    if docs and not dry_run:
        if not db.has_collection(RAW):
            try:
                db.create_collection(RAW)
            except CollectionCreateError:
                if not db.has_collection(RAW):  # lost a race with another ingest
                    raise
        db.collection(RAW).import_bulk(docs, on_duplicate="replace", batch_size=1000)
    return len(docs)


def trim_raw(db, host, source, length):
    """Remove `raw` lines past a file's current end. Grok and Gemini rewrite
    some files in place (Grok's chat_history.jsonl at compaction, Gemini's
    session JSON), and a shorter rewrite would otherwise leave the old
    version's tail behind."""
    col = db.collection(RAW)
    n = length
    while True:
        result = col.delete_many([{"_key": raw_key(host, source, i)} for i in range(n, n + 1000)])
        if not any(isinstance(r, dict) for r in result):
            return
        n += 1000


def ingest_claude_session(db, path, experiment_label, dry_run=False, host=None, machine_id=None, canonical=str):
    """Load one Claude Code session (project JSONL plus its subagent
    transcripts) into the episodes collection. One episode per prose assistant
    turn. Idempotent per assistant uuid. When dry_run, counts what WOULD be
    inserted without writing. Returns the count. Every line of every file
    also goes to `raw` (A27)."""
    col = db.collection(EPISODES)
    count = 0
    for file in claude_session_files(path):
        ingest_raw(db, file, "claude", dry_run=dry_run, host=host, machine_id=machine_id, canonical=canonical)
        for episode in claude_session_to_episodes(file, experiment_label, host=host, machine_id=machine_id, canonical=canonical):
            if not dry_run:
                col.insert(with_typed(episode), overwrite=True)
            count += 1
    return count


def ingest_gateway_file(db, path):
    """Load a pichay gateway log (jsonl of telemetry events) into the episodes
    collection. Only `request_metrics` events become episodes, sequenced per
    session. Idempotent per (session, seq). Returns the number ingested."""
    col = db.collection(EPISODES)
    source = str(path)
    seq_by_session = {}
    count = 0
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("type") != "request_metrics":
                continue
            session = rec.get("session_id") or "unknown"
            seq = seq_by_session.get(session, 0)
            seq_by_session[session] = seq + 1
            episode = gateway_record_to_episode(rec, seq=seq, source_file=source)
            col.insert(with_typed(episode), overwrite=True)
            count += 1
    return count


def ingest_file(db, path):
    """Load a taste_open jsonl into the episodes collection. Idempotent per cycle
    (overwrite by _key). Returns the number of records ingested."""
    col = db.collection(EPISODES)
    source = str(path)
    count = 0
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            episode = record_to_episode(json.loads(line), source_file=source)
            col.insert(with_typed(episode), overwrite=True)
            count += 1
    return count


# User-role messages the Codex harness injects; not the human's (or Claude's)
# prompt. See docs/findings-2026-09-02-codex-rollout-format.md.
_CODEX_INJECTED_TAGS = {
    "environment_context", "codex_internal_context", "recommended_plugins",
    "turn_aborted", "user_instructions", "subagent_notification",
}
_CODEX_INJECTED_PREFIXES = (
    "# AGENTS.md instructions for",
    "Warning: apply_patch was requested via",
)


def _codex_text(content):
    if isinstance(content, str):
        return content
    return "".join(
        c.get("text", "") for c in (content or []) if isinstance(c, dict)
    )


def _codex_injected(text):
    t = text.lstrip()
    if t.startswith(_CODEX_INJECTED_PREFIXES):
        return True
    m = re.match(r"<([A-Za-z_]+)", t)
    return bool(m) and m.group(1) in _CODEX_INJECTED_TAGS


def _iso(s):
    from datetime import datetime

    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def codex_rollout_to_episodes(path, experiment_label=None, host=None, machine_id=None, canonical=str):
    """Yield one episode per prose assistant message in a Codex CLI rollout
    JSONL (`~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`), paired with the
    most recent preceding user prompt — the mirror of
    `claude_session_to_episodes`. Built only on the layers present in every
    observed cli_version (0.0.0 .. 0.151.0): `session_meta` (first one wins;
    forked files carry the parent's second), `turn_context.model`, and
    `response_item` messages with role user/assistant. Never reads
    `event_msg` (absent in 0.147+) or `compacted.replacement_history`
    (replays prompts). Injected user-role context is not a prompt; a
    subagent's task arrives encrypted, so its episodes have an empty
    `user_message` — nobody's words are recoverable, and the field says so.
    The label defaults to the project the rollout's `cwd` was in, so a
    project-scoped search returns what Codex said there; `codex.originator`
    records who the "user" was (Tony, a Claude instance, or a parent agent)."""
    meta = None
    meta_ts = None
    model = None
    last_user, last_user_ts = "", None
    # A forked rollout (session_meta.forked_from_id) begins by replaying the
    # parent's history, all stamped within ~0.1s of the fork's own timestamp;
    # the first live turn_context comes seconds later. Those rows are already
    # episodes of the parent session, so skip them.
    in_replay = False
    with open(path) as f:
        for lineno, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            rtype = rec.get("type")
            p = rec.get("payload") or {}
            if rtype == "session_meta":
                if meta is None:
                    meta = p
                    meta_ts = _iso(rec["timestamp"])
                    in_replay = bool(p.get("forked_from_id"))
                continue
            if rtype == "turn_context":
                model = p.get("model") or model
                if in_replay and (_iso(rec["timestamp"]) - meta_ts).total_seconds() > 1:
                    in_replay = False
                continue
            if in_replay:
                continue
            if rtype != "response_item" or p.get("type") != "message":
                continue
            role = p.get("role")
            text = _codex_text(p.get("content"))
            if role == "user":
                if _codex_injected(text):
                    continue
                last_user, last_user_ts = text, rec.get("timestamp")
                continue
            if role != "assistant" or not text.strip():
                continue
            meta = meta or {}
            session = meta.get("id") or "unknown"
            msg_id = p.get("id") or f"line{lineno}"
            cwd = meta.get("cwd")
            yield {
                "_key": f"{session}-{msg_id}",
                "session_id": session,
                "ts": rec.get("timestamp"),
                "model": model,
                "experiment_label": experiment_label
                or (label_from_path(cwd) if cwd else "codex"),
                "source_file": canonical(path),
                "user_message": last_user,
                "user_ts": last_user_ts,
                "response": text,
                "state": {},
                "state_text": "",
                "activity_log": [],
                "host": host,
                "machine_id": machine_id,
                "codex": {
                    "originator": meta.get("originator"),
                    "cli_version": meta.get("cli_version"),
                    "cwd": cwd,
                    "thread_source": meta.get("thread_source"),
                    "agent_nickname": meta.get("agent_nickname"),
                    "forked_from_id": meta.get("forked_from_id"),
                },
            }


def codex_rollout_files(root):
    """Every rollout file under a Codex sessions tree, oldest first."""
    return sorted(Path(root).glob("*/*/*/rollout-*.jsonl"))


def ingest_codex_rollout(db, path, experiment_label=None, dry_run=False, host=None, machine_id=None, canonical=str):
    """Load one Codex rollout into the episodes collection. Idempotent per
    (session, message id). Returns the count. Every line of the rollout also
    goes to `raw` (A27)."""
    ingest_raw(db, path, "codex", dry_run=dry_run, host=host, machine_id=machine_id, canonical=canonical)
    col = db.collection(EPISODES)
    count = 0
    for episode in codex_rollout_to_episodes(path, experiment_label, host=host, machine_id=machine_id, canonical=canonical):
        if not dry_run:
            col.insert(with_typed(episode), overwrite=True)
        count += 1
    return count


def sweep(db, claude_root, codex_root, since=None, host=None, machine_id=None, canonical=str, label=None):
    """Ingest every session file under a Claude Code projects tree and a Codex
    sessions tree whose mtime is at or after `since` (epoch seconds; None for
    all), idempotently: episodes are keyed by message id and overwritten (spec
    D3/D4). This is the retry for hooks that failed. `canonical` maps each path
    read to the path recorded; `label`, when given, overrides the derived one
    (a tree whose location says more than its directory names, like Cowork's).
    A project directory that is a symlink is skipped: its target is swept under
    its own name, and reading both would relabel the same episodes by whichever
    name sorts last (a renamed project left behind a link to its new name).
    Returns {"claude": (files, episodes), "codex": (files, episodes)}."""
    fresh = lambda f: since is None or f.stat().st_mtime >= since
    claude = [f for f in sorted(Path(claude_root).glob("*/*.jsonl")) if fresh(f) and not f.parent.is_symlink()] if claude_root and Path(claude_root).is_dir() else []
    codex = [f for f in codex_rollout_files(codex_root) if fresh(f)] if codex_root and Path(codex_root).is_dir() else []
    claude_count = sum(
        ingest_claude_session(db, f, label or label_from_project_dir(f.parent.name),
                              host=host, machine_id=machine_id, canonical=canonical)
        for f in claude
    )
    codex_count = sum(
        ingest_codex_rollout(db, f, label, host=host, machine_id=machine_id, canonical=canonical)
        for f in codex
    )
    return {"claude": (len(claude), claude_count), "codex": (len(codex), codex_count)}


def main(argv=None):
    """`python -m khipumaq.ingest claude-session [PATH]`. Without PATH, reads
    the Claude Code hook JSON from stdin and ingests its `transcript_path`
    (SessionEnd hook mode, spec D4). Fails loudly and does not retry: a
    traceback on stderr and a non-zero exit are the contract; the sweep is
    the retry."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="python -m khipumaq.ingest")
    sub = parser.add_subparsers(dest="command", required=True)
    cs = sub.add_parser("claude-session", help="ingest one Claude Code session (path or hook JSON on stdin)")
    cs.add_argument("path", nargs="?", help="project JSONL; omit to read hook JSON from stdin")
    cs.add_argument("--label", help="experiment label (default: derived from the project directory name)")
    cs.add_argument("--host", help="originating hostname (default: this machine)")
    cs.add_argument("--machine-id", help="originating /etc/machine-id (default: this machine)")
    cs.add_argument("--dry-run", action="store_true", help="count without writing")
    cx = sub.add_parser("codex", help="ingest Codex CLI rollout files (one path, --all under --root, or hook JSON on stdin)")
    cx.add_argument("path", nargs="?", help="one rollout JSONL; omit (without --all) to read Codex hook JSON from stdin")
    cx.add_argument("--all", action="store_true", help="every rollout under --root")
    cx.add_argument("--root", default=Path.home() / ".codex" / "sessions", help="Codex sessions tree (default: ~/.codex/sessions)")
    cx.add_argument("--label", help="experiment label (default: the project of each rollout's cwd)")
    cx.add_argument("--host", help="originating hostname (default: this machine)")
    cx.add_argument("--machine-id", help="originating /etc/machine-id (default: this machine)")
    cx.add_argument("--dry-run", action="store_true", help="count without writing")
    args = parser.parse_args(argv)

    if args.command == "codex":
        return _main_codex(args)

    if args.path:
        path = Path(args.path)
    else:
        hook = json.load(sys.stdin)
        path = Path(hook["transcript_path"])
        # Claude Code writes the transcript lazily; a session that ends
        # before its first message has nothing to ingest.
        if not path.exists():
            return 0
    if not path.is_file():
        print(f"claude-session: transcript not found: {path}", file=sys.stderr)
        return 2
    # A session begun before its project was renamed reports the old,
    # now-symlinked directory; record the one the sweep reads (A25).
    path = path.resolve()
    label = args.label or label_from_project_dir(path.parent.name)
    host = args.host or socket.gethostname()
    machine_id = args.machine_id or read_machine_id()

    from khipumaq.db import get_database

    db = get_database()
    count = ingest_claude_session(db, path, label, dry_run=args.dry_run, host=host, machine_id=machine_id)
    verb = "would ingest" if args.dry_run else "ingested"
    if not args.dry_run:
        emit_ingest_event(kind="claude-session", label=label, host=host, count=count, source_file=path)
    print(f"claude-session: {verb} {count} episodes from {path} (label={label}, host={host})")
    return 0


def _main_codex(args):
    import sys

    if args.path and args.all:
        print("codex: give PATH or --all, not both", file=sys.stderr)
        return 2
    if args.all:
        files = codex_rollout_files(args.root)
    elif args.path:
        files = [Path(args.path)]
    else:
        # Codex hook mode (SessionEnd / SubagentStop): the hook JSON names the
        # rollout that just closed. Same contract as the Claude hook.
        hook = json.load(sys.stdin)
        files = [Path(hook.get("agent_transcript_path") or hook["transcript_path"])]
    missing = [f for f in files if not f.is_file()]
    if missing:
        print(f"codex: rollout not found: {missing[0]}", file=sys.stderr)
        return 2
    host = args.host or socket.gethostname()
    machine_id = args.machine_id or read_machine_id()

    from khipumaq.db import get_database

    db = get_database()
    count = 0
    for file in files:
        count += ingest_codex_rollout(db, file, args.label, dry_run=args.dry_run, host=host, machine_id=machine_id)
    verb = "would ingest" if args.dry_run else "ingested"
    where = f"{len(files)} files under {args.root}" if args.all else files[0]
    if not args.dry_run:
        emit_ingest_event(kind="codex", label=args.label, host=host, count=count, source_file=args.root if args.all else files[0])
    print(f"codex: {verb} {count} episodes from {where} (host={host})")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
