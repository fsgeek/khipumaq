import re

from khipumaq.index import ANALYZER, CHAT, CHAT_VIEW, EPISODES, OPT_IN_LABELS, VIEW

def _on(field, make):
    """A SEARCH clause for `field`. The pseudo-field user_typed exists only where a
    paste was marked; elsewhere the whole prompt was typed (or can't be told)."""
    if field != "user_typed":
        return make(field)
    return f"((doc.has_paste == true AND {make('user_typed')}) OR (NOT (doc.has_paste == true) AND {make('user_message')}))"


def _text(fields):
    """AQL expressions for the text of `fields`, user_typed falling back to the prompt."""
    return ", ".join("(doc.has_paste == true ? doc.user_typed : doc.user_message)" if f == "user_typed"
                     else f"doc.{f}" for f in fields)


def _any_tokens(fields):
    return " OR ".join(_on(f, lambda x: f"doc.{x} IN TOKENS(@q, @analyzer)") for f in fields)

_AQL = """
FOR doc IN @@view
  SEARCH ANALYZER(
    __MATCH__,
    @analyzer)
  OPTIONS { waitForSync: true }
  __SCOPE_FILTER__
  __SINCE_FILTER__
  __UNTIL_FILTER__
  __EXCLUDE_FILTER__
  __LITERAL_FILTER__
  LET score = BM25(doc)
  COLLECT unit = __GROUP__
    AGGREGATE best = MAX(score), first = MIN(doc.ts), last = MAX(doc.ts)
    INTO members = {id: doc._id, k: doc._key, s: score, ts: doc.ts}
  SORT __ORDER__
  LIMIT @offset, @limit
  LET ranked = (FOR m IN members SORT __MEMBER_ORDER__ RETURN m)
  LET doc = DOCUMENT(ranked[0].id)
  LET after = doc.session_id == null ? [] : (
    FOR e IN @@col FILTER e.session_id == doc.session_id AND e.ts > doc.ts SORT e.ts LIMIT @after
      RETURN CONCAT_SEPARATOR(" ", e.user_message, e.response))
  LET matched = INTERSECTION(TOKENS(@q, @analyzer), TOKENS(
    CONCAT_SEPARATOR(" ", __TEXT_FIELDS__), @analyzer))
  RETURN { _key: doc._key, cycle: doc.cycle, score: best, matched: matched,
           others: SLICE(ranked[*].k, 1), count: LENGTH(members), first: first, last: last, after: after,
           ts: doc.ts, experiment_label: doc.experiment_label,
           source_file: doc.source_file,
           user_message: doc.user_message, response: doc.response,
           state_text: doc.state_text, user_typed: doc.user_typed, has_paste: doc.has_paste }
"""

_COUNT_MATCHES = """
FOR doc IN @@view
  SEARCH ANALYZER(__MATCH__, @analyzer)
  OPTIONS { waitForSync: true }
  __SCOPE_FILTER__
  __SINCE_FILTER__
  __UNTIL_FILTER__
  __EXCLUDE_FILTER__
  __LITERAL_FILTER__
  COLLECT WITH COUNT INTO n
  RETURN n
"""

_OPT_IN_MATCHES = """
FOR doc IN @@view
  SEARCH ANALYZER(__MATCH__, @analyzer)
  OPTIONS { waitForSync: true }
  __SINCE_FILTER__
  __UNTIL_FILTER__
  COLLECT label = doc.experiment_label WITH COUNT INTO n
  RETURN [label, n]
"""

_COUNT_ALL = """
FOR doc IN @@view
  SEARCH ANALYZER(__ALL_TOKENS__, @analyzer)
  OPTIONS { waitForSync: true }
  __SCOPE_FILTER__
  __SINCE_FILTER__
  __UNTIL_FILTER__
  __EXCLUDE_FILTER__
  __LITERAL_FILTER__
  COLLECT WITH COUNT INTO n
  RETURN n
"""

_FIELDS = ("response", "user_message", "state_text")

# Whose words a search matches. "user" is the turn's prompt: Tony in his own
# sessions, but another agent in subagent and automated ones.
_SPEAKERS = {"any": _FIELDS, "user": ("user_message",), "typed": ("user_typed",),
             "assistant": ("response", "state_text")}
PASTE_MARKING = ("pastes are marked only in Claude Code sessions since 2026-09-20; elsewhere typed and pasted "
                 "text can't be told apart (each hit says typed_known)")

# What one hit stands for: a prompt (its replies are one hit), or a whole session.
_GROUPS = {
    "prompt": '(doc.session_id != null AND doc.user_ts != null) ? CONCAT(doc.session_id, "|", doc.user_ts) : doc._id',
    "session": "doc.session_id != null ? doc.session_id : doc._id",
}
RELATED_KEYS = 5  # keys of other replies (or other matching turns of a session) listed per hit
AFTER_TURNS = 3  # later turns of the same session whose links a hit carries

# A URL ends at whitespace or a closing bracket; trailing sentence punctuation isn't part of it.
_URL = re.compile(r"https?://[^\s<>\"'`)\]}]+")


def _links(*texts, skip=()):
    """The URLs in `texts`, in order, each once, leaving out `skip`."""
    seen, out = set(skip), []
    for text in texts:
        for url in _URL.findall(text or ""):
            url = url.rstrip(".,;:!?")
            if url not in seen:
                seen.add(url)
                out.append(url)
    return out

# How prompts are sorted, then which reply to a prompt is its hit. Time orders
# put an episode with no timestamp last (AQL sorts null first) and show the
# prompt's earliest or latest reply, so a hit's `ts` is what it was sorted by.
_ORDERS = {
    "relevance": ("best DESC", "m.s DESC"),
    "oldest": ("first == null, first ASC, best DESC", "m.ts == null, m.ts ASC, m.s DESC"),
    "newest": ("last DESC, best DESC", "m.ts DESC, m.s DESC"),
}


def _snippet(text, query, width=200, lead=60):
    """`width` characters of `text` around the matched query words, not its
    first `width`: yanantin measured (2026-10-26) that in half of the judged
    searches that existed-but-weren't-found, the answer was in a returned hit
    whose opening stopped before it. Takes the window, starting `lead`
    characters before an occurrence, that holds the most distinct query words
    (earliest on ties), and marks a cut with "…". A hit matched only through
    stemming has no literal occurrence, so it keeps the opening."""
    if len(text) <= width:
        return text
    low = text.lower()
    tokens = {t for t in query.lower().split() if t}
    positions = sorted(m.start() for t in tokens for m in re.finditer(re.escape(t), low))
    if not positions:
        return text[:width] + "…"
    best, best_score = 0, -1
    for pos in positions:
        start = max(0, min(pos - lead, len(text) - width))
        score = sum(1 for t in tokens if t in low[start:start + width])
        if score > best_score:
            best, best_score = start, score
    start = best
    if start > 0:  # begin at a word, not inside one
        space = text.find(" ", start, start + 20)
        if space != -1:
            start = space + 1
    end = start + width
    return ("…" if start > 0 else "") + text[start:end] + ("…" if end < len(text) else "")


def _matched_field(doc, query, fields=_FIELDS):
    """Attribute a hit to the field that best explains it. The search engine
    matched on a stemmed analyzer (text_en), so a literal substring check can
    miss a legitimate match (e.g. query "truncation" -> stem "truncat"). We
    therefore prefer the field with the most literal token overlap, but never
    return None for a doc the engine *did* match: if stemming hides every
    literal token, fall back to the longest non-empty field. This keeps
    matched_field/snippet honest about which prose carried the hit rather than
    silently blanking it (the failure that motivated this project)."""
    tokens = set(query.lower().split())
    best, best_overlap = None, 0
    for field in fields:
        text = (doc.get(field) or "").lower()
        overlap = sum(1 for t in tokens if t in text)
        if overlap > best_overlap:
            best, best_overlap = field, overlap
    if best is not None:
        return best
    # Stemmed-only match: the engine matched but no literal token survived.
    # Attribute to the longest field that actually has content.
    nonempty = [(len(doc.get(f) or ""), f) for f in fields if doc.get(f)]
    return max(nonempty)[1] if nonempty else None


def _searched(scope, since, until, match="any", offset=0, ignored=(), order="relevance", speaker="any",
              group="prompt"):
    """What a search covered, returned with every page of hits: a result that
    doesn't say where it looked can't say what it missed. `ignored_terms` are
    query words the analyzer turns into no tokens (punctuation such as "---";
    text_en keeps stopwords): no hit can match them."""
    excluded = [] if _opt_in(scope) else sorted(OPT_IN_LABELS)
    return {"scope": scope, "since": since, "until": until, "excluded_labels": excluded,
            "match": match, "order": order, "speaker": speaker, "group": group, "offset": offset,
            "ignored_terms": list(ignored)}


_PHRASE = re.compile(r'"([^"]+)"')


def _phrases(query):
    """Quoted phrases, and the query's other words with every quote removed."""
    phrases = [p.strip() for p in _PHRASE.findall(query) if p.strip()]
    return phrases, _PHRASE.sub(" ", query).replace('"', " ")


def _phrase_clauses(phrases, bind_vars, fields):
    """One clause per phrase: its words, in order, in any of `fields`."""
    clauses = []
    for i, phrase in enumerate(phrases):
        bind_vars[f"p{i}"] = phrase
        clauses.append("(" + " OR ".join(_on(f, lambda x, i=i: f"PHRASE(doc.{x}, @p{i})") for f in fields) + ")")
    return clauses


def _literal(aql, bind_vars, exact, fields):
    """Keep only turns whose text holds `exact` character for character: the
    analyzer drops markup, so **Waiter** and Waiter index alike (2026-12-21)."""
    if not exact:
        return aql.replace("  __LITERAL_FILTER__\n", "")
    bind_vars["exact"] = exact
    return aql.replace("__LITERAL_FILTER__", f'FILTER CONTAINS(CONCAT_SEPARATOR(" ", {_text(fields)}), @exact)')


def _coverage(db, labels, since, until):
    """For each opt-in archive whose dates lie wholly outside the window, say so:
    a zero count from an archive that ends before `since` rules nothing out
    (fsgeek.ca's steward, 2026-12-21: chatgpt-chat ends 2026-10-04)."""
    if not (since or until) or not labels or not db.has_collection(CHAT):
        return {}
    out = {}
    for label, first, last in db.aql.execute(
            "FOR d IN @@c FILTER d.experiment_label IN @labels COLLECT label = d.experiment_label "
            "AGGREGATE first = MIN(d.ts), last = MAX(d.ts) RETURN [label, first, last]",
            bind_vars={"@c": CHAT, "labels": list(labels)}):
        if since and last and last < since:
            out[label] = f"ends {last[:10]}, before the window"
        elif until and first and first >= until:
            out[label] = f"begins {first[:10]}, after the window"
    return out


def _opt_in(scope):
    """Whether `scope` names only opt-in archives (one, or a list of them)."""
    labels = [scope] if isinstance(scope, str) else scope
    return all(label in OPT_IN_LABELS for label in labels)


def _word_stems(db, query):
    """Each distinct query word and the analyzer tokens it becomes."""
    words = list(dict.fromkeys(query.split()))
    stems = next(db.aql.execute("RETURN (FOR w IN @w RETURN TOKENS(w, @a))",
                                bind_vars={"w": words, "a": ANALYZER})) if words else []
    return dict(zip(words, stems))


def search(db, query, scope="all", limit=10, view=VIEW, since=None, until=None, match="any", offset=0,
           order="relevance", speaker="any", group="prompt", exclude_session=None, exact=None, min_match=None):
    """Search an ArangoSearch view with BM25 ranking. Defaults to the
    conversation-inclusive view (user_message + response + state_text); `view`
    can target another (e.g. a state-only view for controlled comparison).
    `scope` partitions by `experiment_label`: the default "all" searches every
    corpus in the default view, any other value restricts results to episodes
    with that label (e.g. "claude_code" so a live-session query cannot surface
    taste_open episodes). The opt-in labels (`OPT_IN_LABELS`) are not in the
    default view at all: naming one as `scope` searches their own view, and
    nothing else reaches them.
    `since`/`until` bound the episode timestamp (ISO date or datetime strings,
    inclusive/exclusive). Returns {"total": N, "hits": [...]}: `total` is how
    many episodes matched before LIMIT, so a caller can see it is looking at
    ten of eight thousand and narrow, rather than mistake the page for the
    answer (amendment A7). `total_all` counts only episodes holding every
    query word (A26). `match="all"` returns only those. `offset` continues the
    same search past the first page. Each hit's `matched_terms` are the query
    words it holds, by the same analyzer the engine matched with.
    `order="oldest"|"newest"` sorts the matching prompts by time instead of
    score (fsgeek.ca's steward, 2026-12-07: "when did this start?").
    `speaker="user"|"assistant"` matches only the prompts or only the
    replies; `scope` may be a list of project labels; `group="session"` makes
    one hit per session, with how many of its episodes matched and when
    (a ChatGPT desktop instance, 2026-12-16). `exclude_session` leaves one
    session out, declared in `searched`; hits carry `links`, the URLs in the
    turn, and `links_after`, those in the next AFTER_TURNS turns. Text in
    double quotes must appear as a phrase; other words keep `match`'s meaning.
    `exact` keeps only turns containing those characters, markup included.
    `min_match=N` requires at least N query words; with a time order, match="any"
    and three or more words it defaults to 2 (the Migration steward, 2026-12-25),
    since sorting by time drops the ranking that pushes one-word matches down."""
    if order not in _ORDERS:
        raise ValueError(f"order must be one of {', '.join(_ORDERS)}, not {order!r}")
    if speaker not in _SPEAKERS:
        raise ValueError(f"speaker must be one of {', '.join(_SPEAKERS)}, not {speaker!r}")
    if group not in _GROUPS:
        raise ValueError(f"group must be one of {', '.join(_GROUPS)}, not {group!r}")
    if not isinstance(scope, str):
        scope = list(scope)
        mixed = any(label in OPT_IN_LABELS for label in scope) and not _opt_in(scope)
        if not scope or "all" in scope or mixed:
            raise ValueError("a scope list names project labels, or opt-in archives "
                             f"({', '.join(sorted(OPT_IN_LABELS))}), not both and not \"all\": {scope!r}")
    fields = _SPEAKERS[speaker]
    if not query.strip() and exact:
        query = exact
    phrases, words = _phrases(query)
    if _opt_in(scope) and view == VIEW:
        view = CHAT_VIEW
        if view not in [v["name"] for v in db.views()]:  # a store that never imported chats
            return {"total": 0, "total_all": 0, "hits": [],
                    "searched": {**_searched(scope, since, until, match, offset, order=order, speaker=speaker,
                                             group=group),
                                 "next_offset": offset}}
    stems = _word_stems(db, words)
    # A word the caller typed as one unit but the analyzer splits ("theayllu.org", "ubuntu26-test",
    # a date) is a phrase: its parts must match together, not each on its own (2026-12-25:
    # "theayllu.org" matched every turn holding "org").
    if compounds := [w for w, t in stems.items() if len(t) > 1]:
        phrases = phrases + compounds
        stems = {w: t for w, t in stems.items() if len(t) <= 1}
        words = " ".join(stems)
    phrase_tokens = next(db.aql.execute("RETURN (FOR p IN @p RETURN TOKENS(p, @a))",
                                        bind_vars={"p": phrases, "a": ANALYZER})) if phrases else []
    ignored = [w for w, t in stems.items() if not t] + [p for p, t in zip(phrases, phrase_tokens) if not t]
    phrases = [p for p, t in zip(phrases, phrase_tokens) if t]
    searched = _searched(scope, since, until, match, offset, ignored, order, speaker, group)
    if speaker in ("user", "typed"):
        searched["paste_marking"] = PASTE_MARKING
    archives = searched["excluded_labels"] or ([scope] if isinstance(scope, str) else scope)
    if coverage := _coverage(db, archives if _opt_in(archives) else [], since, until):
        searched["coverage"] = coverage
    for name, value in (("phrases", phrases), ("exact", exact), ("excluded_session", exclude_session)):
        if value:
            searched[name] = value
    bind_vars = {"@view": view, "q": words, "analyzer": ANALYZER, "limit": limit, "offset": offset,
                 "@col": CHAT if view == CHAT_VIEW else EPISODES, "after": AFTER_TURNS}
    tokens = list(dict.fromkeys(t for ts in stems.values() for t in ts))
    required = _phrase_clauses(phrases, bind_vars, fields)
    if not tokens and not required:
        return {"total": 0, "total_all": 0, "hits": [], "searched": {**searched, "next_offset": offset}}
    every_word = _all_tokens(tokens, bind_vars, fields) if tokens else None
    reason = "requested" if min_match else None
    if min_match is None and match == "any" and order != "relevance" and len(tokens) >= 3:
        min_match, reason = 2, ("time order with match=\"any\": at least 2 query words must match, because sorting "
                                "by time drops the ranking that would push one-word matches down; min_match=1 turns "
                                "this off")
    some_words = (f"MIN_MATCH({', '.join(_token_clauses(tokens, bind_vars, fields))}, {min_match})"
                  if match == "any" and min_match and 1 < min_match <= len(tokens) else None)
    if reason:
        searched["min_match"], searched["min_match_reason"] = min_match, reason
    # Every phrase is required. With match="any" the other words only add to the score:
    # a matched phrase satisfies the OR, and a word present still counts toward BM25.
    if some_words:
        condition = " AND ".join(required + [f"({some_words})"])
    elif not required:
        condition = every_word if match == "all" else _any_tokens(fields)
    elif not tokens:
        condition = " AND ".join(required)
    elif match == "all":
        condition = " AND ".join(required + [f"({every_word})"])
    else:
        condition = " AND ".join(required) + f" AND ({' OR '.join(required)} OR {_any_tokens(fields)})"
    all_condition = " AND ".join(required + ([f"({every_word})"] if every_word else []))
    prompt_order, member_order = _ORDERS[order]
    aql = (_AQL.replace("__MATCH__", condition).replace("__ORDER__", prompt_order).replace("__GROUP__", _GROUPS[group])
           .replace("__TEXT_FIELDS__", _text(fields)))
    # AQL rejects unused bind variables: the all-words clause is built for total_all even
    # when the ranking condition doesn't use it.
    main_vars = {k: v for k, v in bind_vars.items() if not re.fullmatch(r"[tp]\d+", k) or f"@{k}" in condition}
    aql = _with_filters(aql.replace("__MEMBER_ORDER__", member_order), main_vars, scope, since, until, exclude_session)
    aql = _literal(aql, main_vars, exact, fields)
    cursor = db.aql.execute(aql, bind_vars=main_vars)
    count_vars = _condition_vars(condition, bind_vars) | {"@view": view}
    count_aql = _with_filters(_COUNT_MATCHES.replace("__MATCH__", condition), count_vars, scope, since, until,
                              exclude_session)
    total = next(db.aql.execute(_literal(count_aql, count_vars, exact, fields), bind_vars=count_vars))
    text_query = " ".join([words, *phrases, exact or ""])
    hits = []
    for doc in cursor:
        if not doc.get("has_paste"):
            doc["user_typed"] = doc.get("user_message")  # nothing marked as pasted
        field = _matched_field(doc, text_query, fields)
        snippet = _snippet(doc.get(field) or "", text_query) if field else ""
        hit = {
                "key": doc["_key"],
                "cycle": doc["cycle"],
                "score": doc["score"],
                # Provenance (amendment A1): a hit's date, project, and
                # source path are worth more than its snippet.
                "ts": doc.get("ts"),
                "experiment_label": doc.get("experiment_label"),
                "source_file": doc.get("source_file"),
                "matched_field": field,
                "matched_terms": phrases + [w for w, t in stems.items() if t and set(t) <= set(doc["matched"])],
                "snippet": snippet,
        }
        if speaker == "typed":  # whether "typed" is known, or just "not marked as pasted"
            hit["typed_known"] = bool(doc.get("has_paste")) or (
                ".claude" in (doc.get("source_file") or "") and (doc.get("ts") or "") >= "2026-09-20")
        # A paper or file is often linked a turn or two after it was discussed (2026-12-19).
        links = _links(doc.get("user_message"), doc.get("response"))
        for name, found in (("links", links), ("links_after", _links(*doc["after"], skip=links))):
            if found:
                hit[name] = found[:RELATED_KEYS]
                if len(found) > RELATED_KEYS:
                    hit[f"{name}_more"] = len(found) - RELATED_KEYS
        # One hit per prompt (its other replies) or per session (its other matching turns):
        # a few keys for recall and a count of the rest, so keys don't crowd out snippets.
        kind = "session" if group == "session" else "prompt"
        if group == "session":
            hit["session_matches"] = {"count": doc["count"], "first": doc["first"], "last": doc["last"]}
        hit[f"same_{kind}_keys"] = doc["others"][:RELATED_KEYS]
        if len(doc["others"]) > RELATED_KEYS:
            hit[f"same_{kind}_more"] = len(doc["others"]) - RELATED_KEYS
        hits.append(hit)
    searched["next_offset"] = offset + len(hits)
    if searched["excluded_labels"] and view == VIEW:
        searched["opt_in_matches"] = _opt_in_matches(db, condition, bind_vars, since, until)
    return {"total": total,
            "total_all": _count_all(db, view, scope, since, until, all_condition, bind_vars, exclude_session,
                                    exact, fields),
            "hits": hits,
            "searched": searched}


def _condition_vars(condition, bind_vars):
    """The bind variables a match condition uses (AQL rejects unused ones)."""
    return {"analyzer": bind_vars["analyzer"]} | {
        k: v for k, v in bind_vars.items() if k != "analyzer" and not k.startswith("@") and f"@{k}" in condition}


def _opt_in_matches(db, condition, bind_vars, since, until):
    """How many episodes in each opt-in archive this search would have
    matched: counts only, nothing read (tupay, 2026-12-02: a plain search
    skipped chatgpt-chat silently, where the idea it was tracing came from)."""
    counts = dict.fromkeys(sorted(OPT_IN_LABELS), 0)
    if CHAT_VIEW not in [v["name"] for v in db.views()]:
        return counts
    aql = _OPT_IN_MATCHES.replace("__MATCH__", condition)
    vars_ = _condition_vars(condition, bind_vars) | {"@view": CHAT_VIEW}
    for marker, name, value in (("__SINCE_FILTER__", "since", since), ("__UNTIL_FILTER__", "until", until)):
        if value is None:
            aql = aql.replace(f"  {marker}\n", "")
        else:
            aql = aql.replace(marker, f"FILTER doc.ts {'>=' if name == 'since' else '<'} @{name}")
            vars_[name] = value
    for label, n in db.aql.execute(aql, bind_vars=vars_):
        if label in counts:
            counts[label] = n
    return counts


def _with_filters(aql, bind_vars, scope, since, until, exclude_session=None):
    filters = {
        # Opt-in labels live in their own view; the NOT IN is a second layer for one misfiled in this one.
        "__SCOPE_FILTER__": (
            ("FILTER doc.experiment_label NOT IN @opt_in", "opt_in", list(OPT_IN_LABELS)) if scope == "all"
            else ("FILTER doc.experiment_label IN @scope", "scope", scope) if isinstance(scope, list)
            else ("FILTER doc.experiment_label == @scope", "scope", scope)
        ),
        "__SINCE_FILTER__": ("FILTER doc.ts >= @since", "since", since),
        "__UNTIL_FILTER__": ("FILTER doc.ts < @until", "until", until),
        "__EXCLUDE_FILTER__": ("FILTER doc.session_id != @exclude_session", "exclude_session", exclude_session),
    }
    for marker, (clause, name, value) in filters.items():
        if value is None:
            aql = aql.replace(f"  {marker}\n", "")
        else:
            aql = aql.replace(marker, clause)
            bind_vars[name] = value
    return aql


def _token_clauses(tokens, bind_vars, fields=_FIELDS):
    """One SEARCH clause per token: that token in any of `fields`."""
    clauses = []
    for i, token in enumerate(tokens):
        bind_vars[f"t{i}"] = token
        clauses.append("(" + " OR ".join(_on(f, lambda x, i=i: f"doc.{x} == @t{i}") for f in fields) + ")")
    return clauses


def _all_tokens(tokens, bind_vars, fields=_FIELDS):
    """The SEARCH condition for "every token, each in any field"."""
    return " AND ".join(_token_clauses(tokens, bind_vars, fields))


def _count_all(db, view, scope, since, until, condition, bind_vars, exclude_session=None, exact=None,
               fields=_FIELDS):
    """How many episodes hold every word of the query, each in any field
    (A26). `total` counts episodes holding any word, so for the usual query,
    a handful of keywords, it measures the commonest word: "ubuntu26-test"
    matched every episode that says "test". Same analyzer, so stemming and
    stopwords count as they do for ranking. Every quoted phrase counts as one
    more thing to hold. `condition` is that conjunction, built by search()."""
    if not condition:
        return 0
    vars_ = _condition_vars(condition, bind_vars) | {"@view": view}
    aql = _with_filters(_COUNT_ALL.replace("__ALL_TOKENS__", condition), vars_, scope, since, until, exclude_session)
    return next(db.aql.execute(_literal(aql, vars_, exact, fields), bind_vars=vars_))
