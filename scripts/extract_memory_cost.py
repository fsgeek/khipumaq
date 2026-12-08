"""Per-session memory-cost rows for qhaway #76, from khipumaq's `raw`.

Spec: qhaway docs/memory-cost-preregistration-2026-10.md (Data section) and
plaza seq 187/189. One JSON line per Claude Code transcript file (host and
path), with the 20 fields qhaway's scripts/memory_cost_report.py reads.
Never writes message text; prints only row counts.

Choices the spec leaves open, declared here and in the plaza post:
- Token usage is counted once per API message (`message.id`): Claude Code
  writes one line per content block, each repeating the same `usage`.
- `model`: the model of the most API messages (excluding "<synthetic>").
  `version`: the Claude Code version on the earliest line that has one.
- `cache_write_1h`/`_5m`: from `usage.cache_creation`; both null for a
  session where no message reports that split.
- `thinking`: sum of `usage.output_tokens_details.thinking_tokens`; null if
  no message reports it.
- `carry_native` is the AutoMem bytes of the earliest `instructions`
  attachment, and `carry_hook` the content bytes of the earliest successful
  qhaway SessionStart hook: the startup load only, not a resumed session's
  reloads (qhaway, plaza seq 397: Q3's 35,000-byte cap is per session start).
  "Earliest" is by timestamp, because raw returns lines unordered; a load
  without a timestamp counts only if no timestamped one exists.
- `read_bytes`/`recall_bytes`: UTF-8 bytes of the tool_result content as the
  transcript holds it; a result Claude Code moved to a separate file counts
  only the preview kept in the transcript.
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from khipumaq.ingest import label_from_project_dir  # noqa: E402

RECALL_TOOLS = {"mcp__qhaway__recall", "mcp__plugin_qhaway_qhaway__recall"}


def _bytes(content):
    if isinstance(content, str):
        return len(content.encode())
    if isinstance(content, list):
        return sum(len((c.get("text") or "").encode()) for c in content if isinstance(c, dict))
    return 0


def _earlier(load, ts, size):
    """Keep the earlier of two loads; one without a timestamp sorts last."""
    order = (ts is None, ts or "")
    return (order, size) if load is None or order < load[0] else load


class Session:
    def __init__(self, host, source):
        self.host, self.source = host, source
        self.sidechain = set()
        self.session_id = self.agent_id = None
        self.ts = []
        self.version = None  # (ts, version)
        self.usage = {}  # message id -> (model, usage)
        self.qhaway_hook = False
        self.instructions_logged = False
        self.native_load = None  # (order, bytes) of the earliest load
        self.hook_load = None
        self.kind_of = {}  # tool_use id -> "read" | "recall"
        self.result_bytes = {}  # tool_use id -> bytes

    def add(self, d):
        if "isSidechain" in d:
            self.sidechain.add(bool(d["isSidechain"]))
        self.session_id = self.session_id or d.get("sessionId")
        self.agent_id = self.agent_id or d.get("agentId")
        ts = d.get("timestamp")
        if ts:
            self.ts.append(ts)
            if d.get("version") and (self.version is None or ts < self.version[0]):
                self.version = (ts, d["version"])
        t = d.get("type")
        msg = d.get("message") if isinstance(d.get("message"), dict) else {}
        if t == "assistant":
            if msg.get("usage") and msg.get("id"):
                self.usage[msg["id"]] = (msg.get("model"), msg["usage"])
            for c in msg.get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                name, inp = c.get("name"), c.get("input") or {}
                if name in RECALL_TOOLS:
                    self.kind_of[c["id"]] = "recall"
                elif name == "Read" and "/memory/" in str(inp.get("file_path", "")):
                    self.kind_of[c["id"]] = "read"
                elif name == "Bash" and "/memory/" in str(inp.get("command", "")):
                    self.kind_of[c["id"]] = "read"
        elif t == "user":
            for c in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    self.result_bytes[c.get("tool_use_id")] = _bytes(c.get("content"))
        elif t == "attachment":
            a = d.get("attachment") or {}
            if a.get("type") == "instructions":
                self.instructions_logged = True
                self.native_load = _earlier(self.native_load, ts, sum(
                    len((f.get("content") or "").encode()) for f in a.get("files") or [] if f.get("type") == "AutoMem"))
            elif (a.get("type") == "hook_success" and a.get("hookEvent") == "SessionStart"
                  and "qhaway" in str(a.get("command", "")) and str(a.get("exitCode")) == "0"):
                self.qhaway_hook = True
                self.hook_load = _earlier(self.hook_load, ts, len((a.get("content") or "").encode()))

    def row(self):
        is_sub = self.sidechain == {True} or "/subagents/" in self.source
        parts = Path(self.source).parts
        project_dir = parts[parts.index("projects") + 1] if "projects" in parts else ""
        models = Counter(m for m, _ in self.usage.values() if m and m != "<synthetic>")
        u = [x for _, x in self.usage.values()]
        split = [x["cache_creation"] for x in u if isinstance(x.get("cache_creation"), dict)]
        think = [x["output_tokens_details"]["thinking_tokens"] for x in u
                 if isinstance(x.get("output_tokens_details"), dict)
                 and x["output_tokens_details"].get("thinking_tokens") is not None]
        tot = lambda k: sum(x.get(k) or 0 for x in u)
        rb = lambda kind: sum(self.result_bytes.get(i, 0) for i, k in self.kind_of.items() if k == kind)
        return {
            "session_id": (self.agent_id or Path(self.source).stem) if is_sub else (self.session_id or Path(self.source).stem),
            "parent_session_id": self.session_id if is_sub else None,
            "host": self.host,
            "project": label_from_project_dir(project_dir) if project_dir else None,
            "model": models.most_common(1)[0][0] if models else None,
            "version": self.version[1] if self.version else None,
            "start": min(self.ts) if self.ts else None,
            "end": max(self.ts) if self.ts else None,
            "input": tot("input_tokens"),
            "cache_read": tot("cache_read_input_tokens"),
            "cache_write_1h": sum(s.get("ephemeral_1h_input_tokens") or 0 for s in split) if split else None,
            "cache_write_5m": sum(s.get("ephemeral_5m_input_tokens") or 0 for s in split) if split else None,
            "output": tot("output_tokens"),
            "thinking": sum(think) if think else None,
            "qhaway_hook": self.qhaway_hook,
            "instructions_logged": self.instructions_logged,
            "carry_native": self.native_load[1] if self.native_load else None,
            "carry_hook": self.hook_load[1] if self.hook_load else 0,
            "read_bytes": rb("read"),
            "recall_bytes": rb("recall"),
        }


def from_lines(host, source, lines):
    s = Session(host, source)
    for line in lines:
        try:
            s.add(json.loads(line))
        except (ValueError, AttributeError, TypeError):
            continue
    return s.row()


def main(out):
    from arango import ArangoClient
    from khipumaq.db import _load_config, config_path

    cfg = _load_config(config_path())
    db = ArangoClient(hosts=f"http://{cfg['host']}:{cfg['port']}", request_timeout=3600).db(
        cfg["database"], username=cfg["user_name"], password=cfg["user_password"])
    sessions = {}
    n = 0
    for host, source, text in db.aql.execute(
            "FOR r IN raw FILTER r.kind == 'claude' AND r.text != null RETURN [r.host, r.source_file, r.text]",
            stream=True, batch_size=5000, ttl=7200):
        key = (host, source)
        if key not in sessions:
            sessions[key] = Session(host, source)
        try:
            sessions[key].add(json.loads(text))
        except (ValueError, AttributeError, TypeError):
            pass
        n += 1
    rows = [s.row() for s in sessions.values()]
    with open(out, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    subs = sum(1 for r in rows if r["parent_session_id"])
    no_split = sum(1 for r in rows if r["cache_write_1h"] is None and (r["input"] or r["output"]))
    print(f"{n} raw lines -> {len(rows)} transcript rows ({len(rows) - subs} main, {subs} subagent); "
          f"{no_split} rows with tokens but no cache-write split")


if __name__ == "__main__":
    main(sys.argv[1])
