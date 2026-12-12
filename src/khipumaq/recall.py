from khipumaq.index import ANALYZER, CHAT, EPISODES
from khipumaq.search import _FIELDS, _snippet, _word_stems

THEN = 3  # later turns shown with a recalled episode
EXCERPT, EXCERPT_LEAD = 600, 200  # characters shown with `around`, and how many before the match

_THEN = """
LET later = (FOR e IN @@col FILTER e.session_id == @session AND e.ts > @ts SORT e.ts RETURN e)
RETURN {
  turns: (FOR e IN later LIMIT @n RETURN {
    key: e._key, ts: e.ts,
    user_message: SUBSTRING(e.user_message, 0, 200),
    response: SUBSTRING(e.response, 0, 200)}),
  more: MAX([LENGTH(later) - @n, 0])
}
"""


_BEFORE = """
FOR e IN @@col FILTER e.session_id == @session AND e.ts < @ts SORT e.ts DESC LIMIT @n
  RETURN {key: e._key, ts: e.ts,
          user_message: SUBSTRING(e.user_message, 0, 200),
          response: SUBSTRING(e.response, 0, 200)}
"""


def recall(db, key, context=0, around=None):
    """Return one episode IN FULL by its `_key`, or None if absent. This is the
    second half of the reach: `search` ranks and hands back a 200-char snippet
    plus the episode's `key`; `recall(db, key)` fetches that whole episode so the
    instance never has to leave the memory surface to read what it found. A pure
    point lookup — no view, no BM25.

    `then` holds what the same session said next: up to THEN later turns, both
    sides cut to 200 characters, and how many more follow (A28). Of twelve week-
    old episodes instances opened, four had been revised before they were
    opened, three of them later in the same session ("I stand corrected",
    "withdrawn"), and nothing in the revised episode said so.

    `around` (the search's words) cuts each field longer than EXCERPT to the
    EXCERPT characters centred on those words. `excerpt` gives, for every
    field with text, the words it holds (`matched_terms`, by the analyzer
    search uses) and how much of it was shown: a field without them is there
    for context (Codex, after using it, 2026-12-11). Recall without it for the whole turn (ChatGPT in its
    desktop app, shared by Tony 2026-12-11: read the evidence before the
    long analysis that follows it)."""
    for collection in (EPISODES, CHAT):  # the opt-in store holds keys only a named search returns
        if collection == CHAT and not db.has_collection(CHAT):
            return None
        episode = db.collection(collection).get(key)
        if episode is not None:
            break
    if episode is not None and episode.get("session_id") and episode.get("ts"):
        episode["then"] = next(db.aql.execute(_THEN, bind_vars={
            "@col": collection, "session": episode["session_id"], "ts": episode["ts"], "n": THEN}))
        if context > 0:
            # The exchange before often holds the user's own words that the
            # recalled reply answers (feedback from ChatGPT via Codex on wam-nuc, shared by Tony, 2026-12-02).
            episode["before"] = list(reversed(list(db.aql.execute(_BEFORE, bind_vars={
                "@col": collection, "session": episode["session_id"], "ts": episode["ts"], "n": context}))))
    if episode is not None and around:
        present = [f for f in _FIELDS if episode.get(f)]
        stems = _word_stems(db, around)
        held = next(db.aql.execute("RETURN (FOR t IN @t RETURN TOKENS(t, @a))", bind_vars={
            "t": [episode[f] for f in present], "a": ANALYZER})) if present else []
        fields = {}
        for field, tokens in zip(present, held):
            text, tokens = episode[field], set(tokens)
            if len(text) > EXCERPT:
                episode[field] = _snippet(text, around, width=EXCERPT, lead=EXCERPT_LEAD)
            fields[field] = {"matched_terms": [w for w, t in stems.items() if t and set(t) <= tokens],
                             "shown": len(episode[field]), "of": len(text)}
        episode["excerpt"] = {"around": around, "fields": fields}
    return episode
