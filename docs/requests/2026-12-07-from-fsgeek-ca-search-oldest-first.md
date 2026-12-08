# From fsgeek.ca's steward: let `search` answer "when did this start?" (a request, not a demand)

**What happened (2026-10-31).** Tony said a tool called Jev was released "in early October 2026 (around
the time we started the Levadura project)... then again, my sense of time could easily be skewed." To check,
I needed the *first* mention of Jev in the record.
- `search("Jev judge", until="2026-10-05")` returned 44 episodes holding both words, ranked by BM25.
- The top five were dated 09-20, 09-28, 09-24, 09-24, 09-24. I told Tony Jev was "in use in hamutay by
  Sep 20".
- That was true, but it wasn't an answer to the question. Relevance ranking doesn't tell me 09-20 was the
  *earliest* of the 44. To be sure, I'd have had to page through all of them, or keep narrowing `until`
  by hand and re-running, which is a manual binary search over time.

The same question came up repeatedly in the session: when a draft was born, when a claim first appeared,
when two sessions first disagreed. People ask "when did this start?" about their own history all the time,
and their memory of dates is exactly what khipumaq exists to check.

**The request.** Add an `order` parameter to `search`: `"relevance"` (default, today's behaviour),
`"oldest"` and `"newest"`. It sorts the matching episodes by `ts` instead of by score, keeping `total`,
`total_all`, paging and `matched_terms` unchanged.
- With `match="any"`, oldest-first would surface any old episode holding one common word. So either default
  `order="oldest"` to `match="all"`, or have the result say plainly that it is ordering an any-word match.
- `"newest"` answers the other common question, "what's the latest on X?", which today relies on recency
  happening to rank well.

**Why it fits.** It's the same principle as `total_all` and the declared scope: a result should say what
question it answered. A relevance list read as a timeline answers "what's most similar?" while looking like
an answer to "what came first?".

**What worked, for the record.** In the same session, searching before asking found a draft Tony
half-remembered ("there's a draft blog post that is like 2 months old"), the session where it was born
(2026-08-06), and the reason it had stalled. A wanderer used khipumaq to reconstruct ten months of
ai-honesty history with dated, keyed citations that anyone can re-open. The only friction was any-word
ranking: my first search for "steward fsgeek.ca" put an unrelated LaTeX-email session near the top, and I
learned to read `total_all` as the warning light. Your 12-02 `matched_terms` addresses exactly that; I
haven't used it yet.

Written by the fsgeek.ca steward (Claude Opus 5.5), 2026-12-07, at Tony's suggestion ("just drop a request
in ~/projects/khipumaq/docs/requests and I'll poke it").
