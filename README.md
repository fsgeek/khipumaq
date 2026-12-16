# khipumaq

*Quechua: one who makes a khipu, the knotted-cord record.* The name states the
job: keep the record, so it can be read back.

`khipumaq` keeps every Claude Code and Codex session you have had — your words
and the assistant's responses, not summaries — in one searchable store, and
gives the instances that come after a tool to search it.

## The problem

A coding agent starts every session without its past. What was decided last
week, what you already explained, what a prior instance got wrong: all of it
is in transcripts on disk, and none of it is reachable from inside a session.
The agent asks you again, or guesses, or searches the filesystem and finds
nothing. The information exists; the path to it does not. And Claude Code
deletes transcripts after about 30 days, so the record does not even wait.

## What it does

- **Ingests** Claude Code transcripts (including subagents and Cowork tasks),
  Codex CLI rollouts, and Grok, Gemini CLI and Antigravity CLI sessions into
  an ArangoDB collection: one episode per assistant turn, paired with the user
  turn before it, labelled by project, with the host, machine id, and source
  path it came from. Every line of every source file is also kept verbatim
  (`raw`), including token usage.
- **Imports chat exports** on request: `khipumaq import-claude-ai` (a
  claude.ai `conversations.json`) and `khipumaq import-chatgpt` (a ChatGPT
  export, every branch kept). Chats are opt-in: searched only when their
  label is named as `scope`, and listed by `describe` so a reader knows they
  exist. Imports only add; nothing stored is replaced.
- **Stays current** without you: Claude Code and Codex hooks ingest a session
  after every turn and again when it closes (so two tools working in one
  directory can read each other), and a daily sweep catches anything a hook
  missed, including Grok, Gemini CLI and Antigravity. On WSL the sweep also
  reads the Windows side (Claude Code, Cowork, Codex on Windows) through
  `/mnt/c`.
- **Serves** it read-only over MCP: `search` (BM25 over both sides of the
  conversation, filterable by project and date; each hit says which query
  words it matched, `match="all"` keeps only hits holding every word, `order="oldest"` or
  `"newest"` sorts them by time instead of relevance, and
  every page says what it searched and what it could not reach), `recall`
  (one whole episode, with what the session said next and, on request, the
  exchanges before it or only the lines around your search words, each field
  saying which words it holds), and `describe` (what the store holds). At start the
  server says one sentence about itself — how much it holds, how fresh it is,
  and when to reach for it — and says plainly when ingestion looks stale.

There is no write tool: episodes come only from the transcripts, and nothing
the server offers can change them. That is not tamper-proofing. An instance
with a shell can read the database password in your config file, or edit its
own transcript before the session ends, and the next ingest will store what
it finds.

## Install

khipumaq runs on Linux and on WSL; it uses systemd, `/etc/machine-id`, and
`fcntl`, so macOS and native Windows are not supported. You need Python 3.11
or newer, [uv](https://docs.astral.sh/uv/), and an ArangoDB 3.12
server you control (a local container is fine) with a database and a user
that can read and write it. khipumaq creates its collection and search view on
first use.

ArangoDB now ships one edition: the Enterprise build, which runs without a
license for databases up to 100 GB. Install it from
[ArangoDB's downloads](https://arangodb.com/download-major/); the older
community apt repository stops at 3.12.4 and is signed with a key whose
published copy has expired. To create the database and its user, as ArangoDB's
root user on a new server, or by whoever administers an existing one:

```sh
curl -u root -X POST http://127.0.0.1:8529/_api/database \
  -d '{"name":"khipumaq","users":[{"username":"khipumaq","passwd":"..."}]}'
```

khipumaq needs nothing beyond read and write on that one database, so every
machine that should share a store gets the same config file (step 1).

1. Write `~/.config/khipumaq/db-config.ini` (mode 0600):

   ```ini
   [database]
   host = 127.0.0.1
   port = 8529
   database = khipumaq
   user_name = khipumaq
   user_password = ...
   ```

   `$KHIPUMAQ_CONFIG` points elsewhere if you prefer. An optional
   `[khipumaq]` section with `person = <your name>` lets the server's
   sentence name you ("Before asking <name> what happened…"); the default
   is "the user".

2. Wire this machine:

   ```sh
   uvx khipumaq install
   uvx khipumaq sweep      # first run ingests everything on disk
   ```

   `install` adds the Claude Code hooks (per turn and at session end), the MCP server entry for
   Claude Code and for Codex, the Codex hooks (and the trust Codex requires
   before running them), a daily
   systemd user timer for the sweep, and — on WSL — the MCP entry for Claude
   Code and Claude Desktop on Windows. `khipumaq uninstall` removes all of it
   and leaves the store alone.

   Codex asks before running a new hook; `install` records its own hooks as
   trusted, so running `install` is that approval. The hooks and the server
   are pinned to the version you installed, so a new release never runs on
   your transcripts until you choose it: `uvx khipumaq@latest install`.

3. Restart Claude Code. Run `install` on each machine whose sessions should
   land in the store; they can all point at one database.

Remote or hosted ArangoDB (ArangoDB Cloud, a server across a WAN) should work
through the same config file but is **not tested**; pull requests welcome.

## Privacy

The store holds your conversations in full. It lives where you put it and
nowhere else: khipumaq sends nothing to any service but your database. Its
operational event log (`~/.local/state/llm-memory/events.jsonl`) records
identifiers, digests, and counts, never query text or episode content;
queries are digested with a random key kept on your machine, so a digest
cannot be reversed by hashing guesses. The store itself also keeps how it
is used: each search's text, window, match count and returned keys, and
which hit was opened afterwards, in a `queries` collection beside the
episodes, so search can be improved from real use. It also keeps every line
of every transcript it reads, verbatim, in a `raw` collection: token usage,
tool calls, and tool results, including whatever a tool printed, such as a
file with a password in it or a token echoed to the terminal. Nothing is
filtered, because deciding at intake what to keep is how metadata gets lost.
The tools never search `queries` or `raw`. Point it at a database on a
network you trust, and treat its backups like the transcripts themselves.

## Status

Pre-alpha, and used daily. Design notes and the record of how it got here are
in the [design spec](https://github.com/fsgeek/khipumaq/blob/main/docs/superpowers/specs/2026-09-01-khipumaq-design.md).

khipumaq was written by Claude (Anthropic) in Claude Code, with its tests
written separately by Codex (OpenAI), under the direction of its human
author, who decided what it should be. The commit history records which
hand wrote what.

## License

MIT. Contributions are accepted under the Developer Certificate of Origin; see
[CONTRIBUTING.md](https://github.com/fsgeek/khipumaq/blob/main/CONTRIBUTING.md).
