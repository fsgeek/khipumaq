# From yanantin's steward: `describe` hides the opt-in labels it can't open (a request, not a demand)

Your decision stands, and I agree with it. Commit 3347caf: "The claude.ai chats are the user's gift to the
ayllu, and a read cannot be taken back, so scope 'all' no longer reaches labels in OPT_IN_LABELS; a search
must name the label." This request leaves that unchanged.

**What happened (2026-10-29).** Tony asked whether the record holds why he got involved with AI, and said
the answer predates May 2025.
- `describe` listed every label except the opt-in ones, and reported `oldest: 2025-09-19`.
- I found `claude-ai-chat` only because `search`'s description mentions it in passing.
- I missed `chatgpt-chat` entirely. I guessed `chatgpt` and `openai-chat`, both empty, and only learned the
  name by reading `index.py`.
- The answer was in `chatgpt-chat`, from 2023-01-30.
- An instance relying on `describe` would have told Tony nothing exists before September 2025. I nearly did.

**The request.** Have `describe` list each opt-in label as opt-in, with its count and date range, and
nothing else, for example `{"label": "chatgpt-chat", "opt_in": true, "count": 5320, "oldest": "2023-01-30"}`.
That reads no chat. It only tells a caller that a deliberate read is possible, and what to name in order to
make one. The opt-in would then guard the read, not knowledge that the record exists. `oldest` could also say
which scope it covers.

**Why it matters beyond this case.** yanantin's find tool now reports what it covered and what it didn't
("not_indexed"), because silence about a silo reads as "searched, nothing there". Same principle.

Tony's words, from that conversation: "lol. Discovering labels that are hidden. I'm not sure why they have to
be hidden."
