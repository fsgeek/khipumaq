"""Read-only MCP server over the episodic store.

Two principles, kept from the retired contract layer (spec D2):

1. No write tool. Episodes are written by ingestion of the faithful record —
   Claude Code transcripts and Codex rollouts — never by the instance
   reaching for the store, so the record stays an artifact rather than
   something the instance can edit about itself.
2. Content-free operational events. `search` and `recall` emit identifiers,
   digests, and counts only; never query text, snippets, or episode bodies.

The server says one sentence about itself at start (spec D5), rebuilt from
the store: what it holds, how fresh it is, and when to reach for it.

Each call is also recorded in the store's `queries` collection (A23): how the
store is used, kept apart from what it holds.

Run for dogfooding:  uv run python -m khipumaq.mcp_server   (stdio transport)
"""

from datetime import UTC, datetime

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from khipumaq.db import get_database, person
from khipumaq.describe import SERVER_NAME
from khipumaq.describe import describe as _describe
from khipumaq.describe import instructions as _instructions
from khipumaq.describe import project_label
from khipumaq.history import QueryHistory, timed
from khipumaq.index import EPISODES
from khipumaq.observability import emit_recall_event, emit_search_event
from khipumaq.recall import recall as _recall
from khipumaq.search import search as _search


def _self_description() -> str:
    """The one sentence the server says about itself (spec D5), rebuilt from
    the store at every start. If the store cannot be reached, say that rather
    than say nothing: the tools below will fail the same way."""
    try:
        return _instructions(get_database(), person=person())
    except Exception as exc:  # noqa: BLE001 — any failure is worth naming
        return (
            f"{SERVER_NAME} could not reach its episode store at start "
            f"({type(exc).__name__}: {exc}); search() and recall() will fail "
            "until that is fixed."
        )


mcp = FastMCP(SERVER_NAME, instructions=_self_description())
history = QueryHistory(get_database, project=project_label())
STARTED = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")  # a Claude Code session starts its server


def _this_session(db, label, started):
    """The calling conversation, if it can be told: the one session in this
    server's project with a turn since the server started. None when there is
    no project label (Codex sets none), or zero or several sessions fit, because
    a wrong guess would hide someone else's conversation (2026-12-19: a reader's
    own conversation kept coming back as a result for itself)."""
    if not label:
        return None
    ids = list(db.aql.execute(
        "FOR e IN @@col FILTER e.experiment_label == @label AND e.ts >= @started AND e.session_id != null "
        "RETURN DISTINCT e.session_id", bind_vars={"@col": EPISODES, "label": label, "started": started}))
    return ids[0] if len(ids) == 1 else None
TOP_LABELS = 30  # describe's default: enough to pick a scope, without the long tail


def _client_info(ctx):
    """The MCP client's name and version from its handshake (Claude Code,
    Codex and Grok each send their own), or None if it sent none."""
    try:
        info = ctx.session.client_params.clientInfo
        return {"name": info.name, "version": info.version}
    except Exception:  # noqa: BLE001 — like the history it feeds, this must not fail the tool
        return None


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search(
    query: str,
    scope: str | list[str] = "all",
    limit: int = 10,
    since: str | None = None,
    until: str | None = None,
    match: str = "any",
    offset: int = 0,
    order: str = "relevance",
    speaker: str = "any",
    group: str = "prompt",
    include_this_session: bool = False,
    exact: str | None = None,
    min_match: int | None = None,
    ctx: Context | None = None,
) -> dict:
    """Search every prior session's turns: the user's own words and the
    assistant's full responses, from Claude Code and Codex sessions on every
    machine where khipumaq is installed, keyed by project label. Use it before
    asking what happened, what was decided, or what a prior instance answered.
    `scope` restricts to one project label (see `describe`); "all" searches
    everything except opt-in labels such as "claude-ai-chat" (the user's past
    claude.ai chats), which a search reaches only by naming them as `scope`.
    `since`/`until` are ISO dates bounding the episode timestamp;
    a week or a month usually cuts the candidates by an order of magnitude.
    Returns {"total": N, "total_all": M, "hits": [...]}: `total` is how many
    episodes hold any query word, `total_all` how many hold every one. Hits are
    ranked over any word; if `total_all` is in the thousands, narrow with
    `scope` or `since` rather than trust the top ten, and if it is 0, the
    words never met in one turn, so try fewer. Hits carry `key`, `score`, `ts`,
    `experiment_label`, `source_file`, and a 200-char snippet; pass `key` to
    `recall` for the whole episode. Each hit's `matched_terms` says which
    query words it holds; `match="all"` returns only episodes holding every
    word. Replies to one prompt in one session are one hit; the others are in
    `same_prompt_keys`. `offset` continues the same search (use
    `searched.next_offset`), and every page carries `searched`: the scope,
    window and labels it could not reach, with `opt_in_matches` counting how
    many episodes in each opt-in archive would have matched, i.e. what a
    fruitless search ruled out and where else to look.
    `order="oldest"` or `"newest"` sorts the matches by time instead of
    relevance: for "when did this first come up?" or "what's the latest on
    it?". Pair it with `match="all"`, or the earliest hit may hold only your
    commonest word (its `matched_terms` will say so).
    `speaker="user"` matches only prompts, `"assistant"` only replies: what
    was asked versus what an assistant said about it (in subagent and
    automated sessions the prompt was written by another agent).
    `speaker="typed"` matches only what the user typed, leaving out text they
    pasted (often another model's words); pastes are marked only in Claude
    Code sessions since 2026-09-20, and each hit's `typed_known` says whether
    its source marks them. When `since`/`until` fall outside an opt-in
    archive's dates, `searched.coverage` says so. `scope` may
    be a list of project labels. `group="session"` gives one hit per
    conversation, with `session_matches` (count, first, last) and up to 20
    `same_session_keys`; with `order="oldest"` it traces an idea over time.
    Hits carry `links` (URLs in the turn) and `links_after` (URLs in the next
    three turns), where a paper is often pasted. Related keys are capped at 5,
    with `same_prompt_more`/`same_session_more` counting the rest. `scope` may
    list both opt-in archives. When the server can tell which session is
    calling, that conversation is left out and `searched.excluded_session` says
    so; `include_this_session=true` keeps it. Text in double quotes must
    appear as a phrase ("as an AI"); unquoted words keep `match`'s meaning.
    `exact` keeps only turns containing those characters, markup included
    (`exact="**Waiter**"`); the words are matched without punctuation.
    With a time order, `match="any"` and three or more words, at least two
    must match (`searched.min_match` says so); `min_match=N` sets the number,
    and `min_match=1` turns it off."""
    history.client = _client_info(ctx)
    db = get_database()
    exclude = None if include_this_session else _this_session(db, project_label(), STARTED)
    result, elapsed = timed(_search, db, query, scope=scope, limit=limit, since=since, until=until,
                            match=match, offset=offset, order=order, speaker=speaker, group=group,
                            exclude_session=exclude, exact=exact, min_match=min_match)
    history.search(query=query, scope=scope, since=since, until=until, limit=limit, result=result, elapsed=elapsed,
                   args={"match": match, "offset": offset, "order": order, "speaker": speaker, "group": group,
                         "include_this_session": include_this_session, "exact": exact, "min_match": min_match})
    emit_search_event(
        query=query,
        scope=scope,
        since=since,
        until=until,
        total=result["total"],
        returned=len(result["hits"]),
        keys=[hit["key"] for hit in result["hits"]],
    )
    return result


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def recall(key: str, context: int = 0, around: str | None = None, ctx: Context | None = None) -> dict | None:
    """Read one episode in full by the `key` from a search hit: the user's
    message, the assistant's whole response, timestamp, model, project label,
    host, and source file. Null if no episode has that key. `then` shows what
    the same session said next (`turns`, and `more` for the rest): read it
    before relying on a claim, because sessions often correct themselves
    minutes later without the earlier turn saying so. `context=N` adds
    `before`: the N exchanges that preceded it in the same session, each with
    its own `key`, often where the user's own words are. `around` (your
    search words) returns only the ~600 characters of each long field
    centred on them, with `excerpt` saying how much was shown of how much:
    read the evidence first, then recall without `around` for the whole
    turn."""
    history.client = _client_info(ctx)
    episode = _recall(get_database(), key, context=context, around=around)
    emit_recall_event(key=key, found=episode is not None)
    history.recall(key=key, found=episode is not None, around=around, args={"context": context, "around": around})
    return episode


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def describe(all_labels: bool = False, ctx: Context | None = None) -> dict:
    """What the store holds: episode count, the largest project labels and
    hosts by episode count, and the oldest/newest timestamps. Read-only; use it
    to pick a `scope` for `search` or to check whether ingestion is current.
    Shows the 30 largest labels and declares the rest in `labels_omitted`;
    `all_labels=true` lists every one."""
    history.client = _client_info(ctx)
    history.describe()
    stats = _describe(get_database())
    rest = stats["labels"][TOP_LABELS:]
    if all_labels or not rest:
        return stats
    return {**stats, "labels": stats["labels"][:TOP_LABELS],
            "labels_omitted": {"labels": len(rest), "episodes": sum(l["count"] for l in rest),
                               "how": "describe(all_labels=true) lists every label"}}


if __name__ == "__main__":
    mcp.run()
