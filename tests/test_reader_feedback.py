"""Changes asked for by khipumaq's readers: yanantin (describe
should name the opt-in labels it can't open, 2026-11-09) and ChatGPT using khipumaq
through Codex 0.173 on wam-nuc, shared by Tony 2026-12-02 (why a hit came back, a little
surrounding conversation, and paging)."""
from uuid import uuid4

from khipumaq import index
from khipumaq.describe import describe, sentence
from khipumaq.index import ensure_chat_index
from khipumaq.recall import recall
from khipumaq.search import search


def _word():
    # The "a" keeps it stemmable: text_en strips a plural "s" only after a vowel,
    # and a hex tail without "a" or "e" (~26%) made "<word>s" miss "<word>".
    return "zqa" + uuid4().hex[:10]


def test_describe_names_each_opt_in_label_with_its_count_and_dates_without_reading_it(isolated_database):
    db, _ = isolated_database
    ensure_chat_index(db)
    chat = db.collection(index.CHAT)
    keys = [chat.insert({"experiment_label": "chatgpt-chat", "ts": ts, "response": "private"})["_key"]
            for ts in ("2023-01-30T10:00:00Z", "2023-02-01T10:00:00Z")]
    try:
        entry = next(o for o in describe(db)["opt_in"] if o["label"] == "chatgpt-chat")
        assert entry["opt_in"] is True and entry["count"] >= 2
        assert entry["oldest"] <= "2023-01-30T10:00:00Z" and "response" not in entry
    finally:
        for k in keys:
            chat.delete(k)


def test_the_startup_sentence_says_the_opt_in_archives_exist_and_how_to_reach_them():
    stats = {"episodes": 10, "newest": "2026-12-02T00:00:00Z", "oldest": "2025-09-19T00:00:00Z",
             "labels": [{"label": "p", "count": 10}], "hosts": [{"host": "h", "count": 10}],
             "opt_in": [{"label": "chatgpt-chat", "opt_in": True, "count": 5, "oldest": "2023-01-30T00:00:00Z",
                         "newest": "2025-12-26T00:00:00Z"}]}
    text = sentence(stats, now=__import__("datetime").datetime(2026, 12, 2, tzinfo=__import__("datetime").UTC))
    assert "`chatgpt-chat`" in text and "2023-01-30" in text and "scope" in text


def test_each_hit_says_which_query_words_it_matched_and_ignored_words_are_declared(stored_episode):
    a, b = _word(), _word()
    both = stored_episode(response=f"{a} and {b} together", experiment_label="t", ts="2026-01-01T00:00:00Z")
    one = stored_episode(response=f"only {b}s here", experiment_label="t", ts="2026-01-01T00:00:00Z")
    result = search(__import__("khipumaq.db", fromlist=["get_database"]).get_database(), f"{a} {b} ---", scope="t")
    hits = {h["key"]: h for h in result["hits"]}
    assert hits[both["_key"]]["matched_terms"] == [a, b]
    assert hits[one["_key"]]["matched_terms"] == [b]  # matched through stemming ("…s")
    assert result["searched"]["ignored_terms"] == ["---"]  # text_en keeps stopwords; it drops tokenless words


def test_match_all_returns_only_episodes_holding_every_word(stored_episode):
    from khipumaq.db import get_database
    a, b = _word(), _word()
    both = stored_episode(response=f"{a} {b}", experiment_label="t", ts="2026-01-01T00:00:00Z")
    stored_episode(response=f"{b} alone", experiment_label="t", ts="2026-01-01T00:00:00Z")
    result = search(get_database(), f"{a} {b}", scope="t", match="all")
    assert [h["key"] for h in result["hits"]] == [both["_key"]]
    assert result["total"] == 1 and result["searched"]["match"] == "all"


def test_offset_continues_the_same_search_and_each_page_declares_its_scope(stored_episode):
    from khipumaq.db import get_database
    w = _word()
    for n in range(3):
        stored_episode(response=" ".join([w] * (3 - n)) + f" filler {n}", experiment_label="t",
                       ts="2026-01-01T00:00:00Z")
    db = get_database()
    first = search(db, w, scope="t", limit=2)
    second = search(db, w, scope="t", limit=2, offset=2)
    assert len(first["hits"]) == 2 and len(second["hits"]) == 1
    assert not {h["key"] for h in first["hits"]} & {h["key"] for h in second["hits"]}
    assert second["searched"]["offset"] == 2 and second["searched"]["scope"] == "t"


def test_recall_with_context_returns_the_exchanges_before_it_each_with_its_key(stored_episode):
    from khipumaq.db import get_database
    session = f"s-{uuid4()}"
    eps = [stored_episode(session_id=session, ts=f"2026-01-01T00:00:0{i}Z", user_message=f"u{i}",
                          response=f"r{i}", experiment_label="t") for i in range(4)]
    got = recall(get_database(), eps[3]["_key"], context=2)
    assert [b["key"] for b in got["before"]] == [eps[1]["_key"], eps[2]["_key"]]
    assert got["before"][0]["user_message"] == "u1"
    assert "before" not in recall(get_database(), eps[3]["_key"])


# From tupay (2026-12-02): a plain search skips the opt-in archives silently,
# and two replies to one prompt take two of the ten slots.

def test_a_search_that_cannot_reach_the_opt_in_archives_counts_what_they_hold(isolated_database):
    from khipumaq.db import get_database
    db, _ = isolated_database
    ensure_chat_index(db)
    w = _word()
    chat = db.collection(index.CHAT)
    keys = [chat.insert({"experiment_label": "chatgpt-chat", "ts": "2023-01-30T10:00:00Z", "response": f"{w} idea"})["_key"]
            for _ in range(2)]
    try:
        result = search(get_database(), w)
        assert result["searched"]["opt_in_matches"]["chatgpt-chat"] == 2
        assert result["hits"] == []
        assert "opt_in_matches" not in search(get_database(), w, scope="chatgpt-chat")["searched"]
    finally:
        for k in keys:
            chat.delete(k)


def test_replies_to_one_prompt_are_one_hit_naming_the_others(stored_episode):
    from khipumaq.db import get_database
    w, session = _word(), f"s-{uuid4()}"
    first = stored_episode(session_id=session, user_ts="2026-12-02T19:25:19Z", ts="2026-12-02T19:25:36Z",
                           user_message=f"prompt {w}", response="first reply", experiment_label="t")
    second = stored_episode(session_id=session, user_ts="2026-12-02T19:25:19Z", ts="2026-12-02T19:25:52Z",
                            user_message=f"prompt {w}", response="second reply", experiment_label="t")
    other = stored_episode(session_id=f"s-{uuid4()}", user_ts="2026-12-01T00:00:00Z", ts="2026-12-01T00:00:01Z",
                           user_message=f"another {w}", response="reply", experiment_label="t")
    result = search(get_database(), w, scope="t", limit=10)
    keys = [h["key"] for h in result["hits"]]
    assert len(keys) == 2 and other["_key"] in keys
    merged = next(h for h in result["hits"] if h["key"] in (first["_key"], second["_key"]))
    assert set(merged["same_prompt_keys"]) | {merged["key"]} == {first["_key"], second["_key"]}
    assert result["total"] == 3  # total still counts episodes


def test_next_offset_continues_after_collapsed_replies_without_repeating(stored_episode):
    from khipumaq.db import get_database
    w = _word()
    for n in range(3):
        session = f"s-{uuid4()}"
        for r in range(2):
            stored_episode(session_id=session, user_ts=f"2026-12-0{n+1}T00:00:00Z", ts=f"2026-12-0{n+1}T00:00:0{r+1}Z",
                           user_message=f"{w} " * (3 - n), response=f"reply {r}", experiment_label="t")
    db = get_database()
    page1 = search(db, w, scope="t", limit=2)
    page2 = search(db, w, scope="t", limit=2, offset=page1["searched"]["next_offset"])
    shown = [h["key"] for h in page1["hits"] + page2["hits"]]
    shown += [k for h in page1["hits"] + page2["hits"] for k in h["same_prompt_keys"]]
    assert len(page1["hits"]) == 2 and len(page2["hits"]) == 1
    assert len(shown) == len(set(shown)) == 6


def test_order_oldest_and_newest_sort_by_time_not_relevance(stored_episode):
    """fsgeek.ca's steward, 2026-12-07: "when did this start?" needs the
    earliest match, and a relevance ranking only looks like a timeline."""
    from khipumaq.db import get_database
    w = _word()
    # The oldest is the weakest match: relevance would put it last.
    old = stored_episode(response=f"{w}", user_message="x " * 50, experiment_label="t", ts="2025-01-01T00:00:00Z")
    mid = stored_episode(response=f"{w} {w} {w}", experiment_label="t", ts="2025-06-01T00:00:00Z")
    new = stored_episode(response=f"{w} {w}", experiment_label="t", ts="2026-01-01T00:00:00Z")
    stored_episode(response=f"{w}", experiment_label="t", ts=None)  # no timestamp: never "oldest"
    db = get_database()
    oldest = search(db, w, scope="t", order="oldest")
    assert [h["key"] for h in oldest["hits"]][:3] == [old["_key"], mid["_key"], new["_key"]]
    assert oldest["hits"][-1]["ts"] is None
    assert oldest["searched"]["order"] == "oldest" and oldest["total"] == 4
    newest = search(db, w, scope="t", order="newest", limit=1)
    assert [h["key"] for h in newest["hits"]] == [new["_key"]]
    page2 = search(db, w, scope="t", order="newest", limit=1, offset=newest["searched"]["next_offset"])
    assert [h["key"] for h in page2["hits"]] == [mid["_key"]]
    assert search(db, w, scope="t")["searched"]["order"] == "relevance"


def test_time_order_shows_a_prompts_earliest_or_latest_reply(stored_episode):
    from khipumaq.db import get_database
    w, session = _word(), f"s-{uuid4()}"
    first = stored_episode(session_id=session, user_ts="2026-12-02T19:25:19Z", ts="2026-12-02T19:25:36Z",
                           user_message=f"prompt {w}", response="first reply", experiment_label="t")
    last = stored_episode(session_id=session, user_ts="2026-12-02T19:25:19Z", ts="2026-12-02T19:25:52Z",
                          user_message=f"prompt {w}", response=f"second reply {w} {w}", experiment_label="t")
    db = get_database()
    assert search(db, w, scope="t", order="oldest")["hits"][0]["key"] == first["_key"]
    assert search(db, w, scope="t", order="newest")["hits"][0]["key"] == last["_key"]


def test_an_unknown_order_is_refused_not_ignored(stored_episode):
    import pytest
    from khipumaq.db import get_database
    with pytest.raises(ValueError, match="order"):
        search(get_database(), _word(), order="chronological")


def test_recall_around_returns_the_lines_near_the_match_and_says_what_it_cut(stored_episode):
    """ChatGPT in its desktop app, shared by Tony 2026-12-11: recall gave the whole
    exchange, long later analysis included, when it wanted the few lines around
    the match: "read the evidence before absorbing someone else's interpretation"."""
    from khipumaq.db import get_database
    w = _word()
    analysis = "Interpretation follows at length. " * 200
    response = "Opening remarks. " * 100 + f"The evidence: {w} was seen at noon. " + analysis
    ep = stored_episode(user_message=f"where is {w}?", response=response, experiment_label="t",
                        ts="2026-01-01T00:00:00Z")
    db = get_database()
    short = recall(db, ep["_key"], around=w)
    assert w in short["response"] and len(short["response"]) <= 602  # 600 plus the cut marks
    assert short["user_message"] == f"where is {w}?"  # short fields stay whole
    assert short["excerpt"]["around"] == w
    assert short["excerpt"]["fields"] == {
        "response": {"matched_terms": [w], "shown": len(short["response"]), "of": len(response)},
        "user_message": {"matched_terms": [w], "shown": len(f"where is {w}?"), "of": len(f"where is {w}?")}}
    full = recall(db, ep["_key"])
    assert full["response"] == response and "excerpt" not in full  # expanding is recall without `around`


def test_recall_around_says_which_fields_hold_the_words(stored_episode):
    """Codex, after using around (2026-12-11): the response came back as an
    excerpt too, without the words, and nothing said it was only context."""
    from khipumaq.db import get_database
    w = _word()
    ep = stored_episode(user_message="Kimi said: " + "x " * 400 + f"{w}s in the water " + "y " * 400,
                        response="Later commentary. " * 300, experiment_label="t", ts="2026-01-01T00:00:00Z")
    fields = recall(get_database(), ep["_key"], around=w)["excerpt"]["fields"]
    assert fields["user_message"]["matched_terms"] == [w]  # through stemming ("…s")
    assert fields["response"]["matched_terms"] == []
    assert fields["response"]["shown"] < fields["response"]["of"]


# A ChatGPT desktop instance new to khipumaq, shared by Tony 2026-12-16: search by speaker,
# across a chosen set of projects, and grouped by conversation in time order.

def test_speaker_restricts_matching_to_the_prompt_or_the_reply(stored_episode):
    import pytest
    from khipumaq.db import get_database
    w = _word()
    said = stored_episode(user_message=f"I said {w}", response="noted", experiment_label="t", ts="2026-01-01T00:00:00Z")
    told = stored_episode(user_message="what did I say?", response=f"you said {w}", experiment_label="t",
                          ts="2026-01-02T00:00:00Z")
    db = get_database()
    user = search(db, w, scope="t", speaker="user")
    assert [h["key"] for h in user["hits"]] == [said["_key"]]
    assert user["total"] == user["total_all"] == 1 and user["searched"]["speaker"] == "user"
    assert user["hits"][0]["matched_field"] == "user_message"
    assistant = search(db, w, scope="t", speaker="assistant", match="all")
    assert [h["key"] for h in assistant["hits"]] == [told["_key"]]
    assert search(db, w, scope="t")["total"] == 2 and search(db, w, scope="t")["searched"]["speaker"] == "any"
    with pytest.raises(ValueError, match="speaker"):
        search(db, w, speaker="tony")


def test_scope_can_name_several_projects(stored_episode):
    import pytest
    from khipumaq.db import get_database
    w = _word()
    keys = {label: stored_episode(response=w, experiment_label=label, ts="2026-01-01T00:00:00Z")["_key"]
            for label in ("t1", "t2", "t3")}
    db = get_database()
    result = search(db, w, scope=["t1", "t2"])
    assert {h["key"] for h in result["hits"]} == {keys["t1"], keys["t2"]}
    assert result["total"] == 2 and result["total_all"] == 2 and result["searched"]["scope"] == ["t1", "t2"]
    for bad in (["t1", "chatgpt-chat"], ["t1", "all"], []):
        with pytest.raises(ValueError, match="scope"):
            search(db, w, scope=bad)


def test_group_session_gives_one_hit_per_conversation_in_time_order(stored_episode):
    import pytest
    from khipumaq.db import get_database
    w, a, b = _word(), f"s-{uuid4()}", f"s-{uuid4()}"
    a_eps = [stored_episode(session_id=a, user_ts=f"2025-01-0{d}T00:00:00Z", ts=f"2025-01-0{d}T00:00:05Z",
                            user_message=f"{w} again", response="r", experiment_label="t") for d in (1, 2, 3)]
    b_ep = stored_episode(session_id=b, user_ts="2025-06-01T00:00:00Z", ts="2025-06-01T00:00:05Z",
                          user_message=f"{w} {w} {w}", response="r", experiment_label="t")
    db = get_database()
    result = search(db, w, scope="t", group="session", order="oldest")
    first, second = result["hits"]
    assert first["key"] == a_eps[0]["_key"] and second["key"] == b_ep["_key"]
    assert first["session_matches"] == {"count": 3, "first": "2025-01-01T00:00:05Z", "last": "2025-01-03T00:00:05Z"}
    assert set(first["same_session_keys"]) == {a_eps[1]["_key"], a_eps[2]["_key"]}
    assert result["total"] == 4 and result["searched"]["group"] == "session" and result["searched"]["next_offset"] == 2
    assert "same_session_keys" not in search(db, w, scope="t")["hits"][0]
    with pytest.raises(ValueError, match="group"):
        search(db, w, group="day")


# A ChatGPT desktop instance re-finding a paper (shared by Tony 2026-12-19): the link was two
# turns after the hit; related keys crowded out snippets; the current conversation came back
# as a result for itself; both chat archives couldn't be searched in one call.

def test_hits_carry_the_links_in_the_turn_and_in_the_turns_just_after(stored_episode):
    from khipumaq.db import get_database
    w, s = _word(), f"s-{uuid4()}"
    hit = stored_episode(session_id=s, user_ts="2026-12-18T10:00:00Z", ts="2026-12-18T10:00:05Z",
                         user_message=f"that {w} paper, see https://example.org/a.", response="which one?",
                         experiment_label="t")
    stored_episode(session_id=s, user_ts="2026-12-18T10:02:00Z", ts="2026-12-18T10:02:05Z",
                   user_message="abstract pasted", response="got it", experiment_label="t")
    stored_episode(session_id=s, user_ts="2026-12-18T10:03:00Z", ts="2026-12-18T10:03:05Z",
                   user_message="here: https://arxiv.org/abs/2612.00001 (and https://example.org/a)",
                   response="thanks", experiment_label="t")
    plain = stored_episode(user_message=f"{w} without links", response="none", experiment_label="t",
                           ts="2026-01-01T00:00:00Z")
    hits = {h["key"]: h for h in search(get_database(), w, scope="t")["hits"]}
    assert hits[hit["_key"]]["links"] == ["https://example.org/a"]
    assert hits[hit["_key"]]["links_after"] == ["https://arxiv.org/abs/2612.00001"]
    assert "links" not in hits[plain["_key"]] and "links_after" not in hits[plain["_key"]]


def test_related_keys_are_capped_with_a_count_of_the_rest(stored_episode):
    from khipumaq.db import get_database
    from khipumaq.search import RELATED_KEYS
    w, s = _word(), f"s-{uuid4()}"
    for n in range(RELATED_KEYS + 3):
        stored_episode(session_id=s, user_ts="2026-12-18T10:00:00Z", ts=f"2026-12-18T10:00:{n:02d}Z",
                       user_message=f"prompt {w}", response=f"reply {n}", experiment_label="t")
    hit = search(get_database(), w, scope="t")["hits"][0]
    assert len(hit["same_prompt_keys"]) == RELATED_KEYS and hit["same_prompt_more"] == 2
    session = search(get_database(), w, scope="t", group="session")["hits"][0]
    assert len(session["same_session_keys"]) == RELATED_KEYS and session["same_session_more"] == 2


def test_both_chat_archives_can_be_searched_in_one_call(isolated_database):
    import pytest
    from khipumaq.db import get_database
    db, _ = isolated_database
    ensure_chat_index(db)
    w = _word()
    chat = db.collection(index.CHAT)
    keys = [chat.insert({"experiment_label": label, "ts": "2024-01-01T00:00:00Z", "response": f"{w} idea"})["_key"]
            for label in ("chatgpt-chat", "claude-ai-chat")]
    try:
        result = search(get_database(), w, scope=["chatgpt-chat", "claude-ai-chat"])
        assert {h["key"] for h in result["hits"]} == set(keys) and result["searched"]["excluded_labels"] == []
        with pytest.raises(ValueError, match="scope"):
            search(get_database(), w, scope=["t", "chatgpt-chat"])
    finally:
        for k in keys:
            chat.delete(k)


def test_a_named_session_is_left_out_and_the_result_says_so(stored_episode):
    from khipumaq.db import get_database
    w, me = _word(), f"s-{uuid4()}"
    stored_episode(session_id=me, user_ts="2026-12-19T10:00:00Z", ts="2026-12-19T10:00:05Z",
                   user_message=f"I am searching for {w}", response="ok", experiment_label="t")
    other = stored_episode(session_id=f"s-{uuid4()}", user_ts="2026-12-01T00:00:00Z", ts="2026-12-01T00:00:05Z",
                           user_message=f"the real {w}", response="r", experiment_label="t")
    result = search(get_database(), w, scope="t", exclude_session=me)
    assert [h["key"] for h in result["hits"]] == [other["_key"]] and result["total"] == 1
    assert result["searched"]["excluded_session"] == me


def test_the_server_names_its_own_session_only_when_one_session_fits(stored_episode):
    from khipumaq.db import get_database
    from khipumaq.mcp_server import _this_session
    label, started = f"lbl-{uuid4().hex[:6]}", "2026-12-19T10:00:00Z"
    stored_episode(session_id="old", user_ts="2026-12-18T09:00:00Z", ts="2026-12-18T09:00:05Z",
                   user_message="x", response="y", experiment_label=label)
    stored_episode(session_id="mine", user_ts="2026-12-19T10:05:00Z", ts="2026-12-19T10:05:05Z",
                   user_message="x", response="y", experiment_label=label)
    db = get_database()
    assert _this_session(db, label, started) == "mine"
    stored_episode(session_id="another", user_ts="2026-12-19T10:06:00Z", ts="2026-12-19T10:06:05Z",
                   user_message="x", response="y", experiment_label=label)
    assert _this_session(db, label, started) is None  # two fit: can't tell, so leave both in
    assert _this_session(db, None, started) is None


def test_links_are_capped_with_a_count_of_the_rest(stored_episode):
    """Live, one hit carried 22 links, the crowding the reader asked to remove."""
    from khipumaq.db import get_database
    from khipumaq.search import RELATED_KEYS
    w = _word()
    urls = " ".join(f"https://example.org/{n}" for n in range(RELATED_KEYS + 4))
    stored_episode(user_message=f"{w} sources: {urls}", response="ok", experiment_label="t", ts="2026-01-01T00:00:00Z")
    hit = search(get_database(), w, scope="t")["hits"][0]
    assert hit["links"] == [f"https://example.org/{n}" for n in range(RELATED_KEYS)] and hit["links_more"] == 4


# The query log (2026-12-21): 129 of 1,117 searches quoted a phrase, which khipumaq ignored.
# Tony's **Waiter** question: the analyzer drops the markdown, so only a literal check can see it.

def test_a_quoted_phrase_must_appear_as_a_phrase(stored_episode):
    from khipumaq.db import get_database
    a, b = _word(), _word()
    together = stored_episode(response=f"before {a} {b} after", experiment_label="t", ts="2026-01-01T00:00:00Z")
    apart = stored_episode(response=f"{b} and later {a}", experiment_label="t", ts="2026-01-02T00:00:00Z")
    result = search(get_database(), f'"{a} {b}"', scope="t")
    assert [h["key"] for h in result["hits"]] == [together["_key"]]
    assert result["total"] == result["total_all"] == 1 and result["searched"]["phrases"] == [f"{a} {b}"]
    assert result["hits"][0]["matched_terms"] == [f"{a} {b}"]
    assert {h["key"] for h in search(get_database(), f"{a} {b}", scope="t")["hits"]} == {together["_key"], apart["_key"]}


def test_a_phrase_is_required_and_other_words_rank(stored_episode):
    from khipumaq.db import get_database
    a, b, w = _word(), _word(), _word()
    both = stored_episode(response=f"{a} {b} with {w}", experiment_label="t", ts="2026-01-01T00:00:00Z")
    phrase_only = stored_episode(response=f"{a} {b} alone", experiment_label="t", ts="2026-01-02T00:00:00Z")
    stored_episode(response=f"just {w}", experiment_label="t", ts="2026-01-03T00:00:00Z")
    result = search(get_database(), f'"{a} {b}" {w}', scope="t")
    assert [h["key"] for h in result["hits"]] == [both["_key"], phrase_only["_key"]]
    assert result["total"] == 2 and result["total_all"] == 1
    assert [h["key"] for h in search(get_database(), f'"{a} {b}" {w}', scope="t", match="all")["hits"]] == [both["_key"]]


def test_exact_keeps_only_turns_with_those_characters(stored_episode):
    from khipumaq.db import get_database
    w = _word()
    bold = stored_episode(response=f"**{w}**: the waiter speaks", experiment_label="t", ts="2026-01-01T00:00:00Z")
    stored_episode(response=f"{w} said plainly", experiment_label="t", ts="2026-01-02T00:00:00Z")
    result = search(get_database(), w, scope="t", exact=f"**{w}**")
    assert [h["key"] for h in result["hits"]] == [bold["_key"]]
    assert result["total"] == result["total_all"] == 1 and result["searched"]["exact"] == f"**{w}**"
    assert [h["key"] for h in search(get_database(), "", scope="t", exact=f"**{w}**")["hits"]] == [bold["_key"]]


# fsgeek.ca's second steward, 2026-12-21: speaker="user" returned text Tony had pasted from
# ChatGPT as his own words; and opt_in_matches didn't say chatgpt-chat ends before the window.

def _pasted(text, pid="p1"):
    return f'<pasted_content id="{pid}">{text}</pasted_content id="{pid}">'


def test_typed_matches_only_what_the_user_typed_not_what_they_pasted(stored_episode):
    from khipumaq.db import get_database
    from khipumaq.ingest import with_typed
    w = _word()
    typed = stored_episode(**with_typed({"user_message": f"my own idea: {w}", "response": "ok",
                                         "experiment_label": "t", "ts": "2026-12-08T19:00:00Z",
                                         "source_file": "/home/u/.claude/projects/p/s.jsonl"}))
    pasted = stored_episode(**with_typed({"user_message": f"what ChatGPT said: {_pasted(f'{w} manufactures silence')} thoughts?",
                                          "response": "ok", "experiment_label": "t", "ts": "2026-12-08T20:00:00Z",
                                          "source_file": "/home/u/.claude/projects/p/s.jsonl"}))
    old = stored_episode(user_message=f"{w} from long ago", response="ok", experiment_label="t",
                         ts="2026-03-01T00:00:00Z", source_file="/home/u/.codex/sessions/r.jsonl")
    assert pasted["user_typed"] == "what ChatGPT said:  thoughts?" and "user_typed" not in typed
    db = get_database()
    result = search(db, w, scope="t", speaker="typed")
    hits = {h["key"]: h for h in result["hits"]}
    assert set(hits) == {typed["_key"], old["_key"]} and result["total"] == 2
    assert hits[typed["_key"]]["typed_known"] is True and hits[old["_key"]]["typed_known"] is False
    assert "2026-09-20" in result["searched"]["paste_marking"]
    assert {h["key"] for h in search(db, w, scope="t", speaker="user")["hits"]} == {typed["_key"], pasted["_key"], old["_key"]}
    assert [h["key"] for h in search(db, f'"{w} manufactures"', scope="t", speaker="typed")["hits"]] == []


def test_backfill_marks_pastes_in_episodes_already_stored(stored_episode):
    from khipumaq.db import get_database
    from khipumaq.ingest import backfill_typed
    ep = stored_episode(user_message=f"see {_pasted('quoted words')} and mine", response="r", experiment_label="t",
                        ts="2026-12-01T00:00:00Z")
    db = get_database()
    assert backfill_typed(db) >= 1
    assert db.collection(index.EPISODES).get(ep["_key"])["user_typed"] == "see  and mine"


def test_a_window_outside_an_archive_is_declared(isolated_database):
    from khipumaq.db import get_database
    db, _ = isolated_database
    ensure_chat_index(db)
    chat = db.collection(index.CHAT)
    keys = [chat.insert({"experiment_label": "chatgpt-chat", "ts": ts, "response": "an idea"})["_key"]
            for ts in ("2023-01-30T00:00:00Z", "2026-10-04T14:56:47Z")]
    try:
        after = search(get_database(), "idea", since="2026-11-15")["searched"]
        assert after["coverage"]["chatgpt-chat"] == "ends 2026-10-04, before the window"
        before = search(get_database(), "idea", until="2022-01-01")["searched"]
        assert before["coverage"]["chatgpt-chat"] == "begins 2023-01-30, after the window"
        assert "coverage" not in search(get_database(), "idea", since="2024-01-01")["searched"]
    finally:
        for k in keys:
            chat.delete(k)


def test_a_word_the_analyzer_splits_is_a_phrase(stored_episode):
    """A candidate steward at theayllu.org, 2026-12-25: "theayllu.org" became "theayllu" OR "org",
    so eidolon showed 27 matches, all on "org" (usenix.org, sigops.org), with matched_terms []."""
    from khipumaq.db import get_database
    name, other = f"{_word()}.org", f"{_word()}.org"
    right = stored_episode(response=f"see {name} for it", experiment_label="t", ts="2026-01-01T00:00:00Z")
    stored_episode(response=f"see {other} instead", experiment_label="t", ts="2026-01-02T00:00:00Z")
    result = search(get_database(), name, scope="t")
    assert [h["key"] for h in result["hits"]] == [right["_key"]]
    assert result["hits"][0]["matched_terms"] == [name] and result["searched"]["phrases"] == [name]
    assert result["total"] == result["total_all"] == 1


def test_a_time_ordered_any_word_search_needs_two_words_on_longer_queries(stored_episode):
    """The Migration steward, 2026-12-25: order="newest" with match="any" returned anything
    sharing one word, mostly unrelated conversations, some personal."""
    from khipumaq.db import get_database
    a, b, c = _word(), _word(), _word()
    two = stored_episode(response=f"{a} and {b}", experiment_label="t", ts="2026-01-01T00:00:00Z")
    one = stored_episode(response=f"only {a}", experiment_label="t", ts="2026-01-03T00:00:00Z")
    other = stored_episode(response=f"just {c}", experiment_label="t", ts="2026-01-02T00:00:00Z")
    db = get_database()
    newest = search(db, f"{a} {b} {c}", scope="t", order="newest")
    assert [h["key"] for h in newest["hits"]] == [two["_key"]] and newest["total"] == 1
    assert newest["searched"]["min_match"] == 2 and "time order" in newest["searched"]["min_match_reason"]
    assert len(search(db, f"{a} {b} {c}", scope="t")["hits"]) == 3  # relevance order unchanged
    assert len(search(db, f"{a} {b} {c}", scope="t", order="newest", min_match=1)["hits"]) == 3
    assert [h["key"] for h in search(db, f"{a} {b}", scope="t", order="newest")["hits"]] == [one["_key"], two["_key"]]
