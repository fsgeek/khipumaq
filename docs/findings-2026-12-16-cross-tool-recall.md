# Does memory cross between AI vendors? Recalls by reader and writer, 2026-10-24 to 2026-12-16

Tony asked on 2026-10-24 whether pooling sessions from many AI tools is more useful, or only more volume. Since
commit 58a0dc6 (10-24) every query in the log records the MCP client that asked. This counts **recalls**, where an
instance chose to open an episode in full, by the vendor of the reader and the vendor of the tool that wrote the
episode.

## Method

- **Reader**, from the client name: `claude-code` and `local-agent-mode-khipumaq` (Claude Desktop) are Anthropic.
  `codex-mcp-client` is OpenAI; that covers the Codex CLI and, as version 0.174.0-alpha, the ChatGPT desktop app,
  confirmed by its first `around` recall on 12-12. `grok-shell-khipumaq` is xAI. Clients that sent no name, all
  before 10-24, are left out, as is the `khipumaq-selftest` record.
- **Writer**, from the episode's `source_file`: `.claude/`, Claude Desktop sessions, claude.ai exports and pichay
  are Anthropic; `.codex/` and ChatGPT exports are OpenAI; `.gemini/` and Antigravity are Google; `.grok/` is xAI.
- Only recalls that found their episode are counted: 483 from 10-24T21:16Z to 12-16T04:49Z.
- **Two bursts are separated out, not counted as use:**
  - 172 recalls on 10-26, 13:31–15:08Z, from Codex 0.163.0 in many one-minute sessions. These were yanantin's
    adjudication run (its judge is Codex by design; the sessions' own episodes are labelled
    `yanantin_construction`). An instrument.
  - 26 recalls on 12-12, 17:37–17:39Z, from one Codex 0.171.0 session prompted "You are the BIOGRAPHER for a handoff
    experiment". The custodian commissioned it to write a blind account of its tenure. Cross-vendor reading, but
    assigned, not chosen.

## Result: of 285 organic recalls, 83 (29%) crossed vendors

| reader ← writer | recalls |
|---|---:|
| Anthropic ← Anthropic | 190 |
| **OpenAI ← Anthropic** | **45** |
| **Anthropic ← OpenAI** | **27** |
| OpenAI ← OpenAI | 10 |
| **xAI ← Anthropic** | **5** |
| **xAI ← OpenAI** | **5** |
| xAI ← xAI | 2 |
| **Anthropic ← Google** | **1** |

- **OpenAI readers mostly read Claude's record:** 45 of 55, or 82%. Most of the ayllu's project work happened in
  Claude Code sessions, so a Codex or ChatGPT instance that wants a project's history has to find it there. Without
  the pooled store, those 45 reads would have had nothing to read.
- **Claude readers crossed less, but not rarely:** 27 of 218 read OpenAI-written episodes (12%), and 1 read a
  Google-written one. Codex wrote about 30% of the default store's episodes, so Claude reads Codex less often than
  chance would predict. The 27 come from six projects (tampu 16, yanantin 4, tessera 3, fsgeek.ca 2, tupay 1,
  hamutay 1), so they aren't one session's habit.
- **Grok** read 12 episodes, and 10 of them were written by another vendor.

## What this cannot say

- **It undercounts.** Since 10-26, search snippets are centred on the matched words, so an instance can use what it
  found without opening it. Those uses aren't recalls, and this count can't see them. On first pages of search
  results, 2,661 of 5,624 logged hits were written by another vendor (bursts included), but being shown a hit is
  not using it.
- **A recall is not a useful recall.** It shows an instance chose to read across vendors, not that the reading
  helped.
- **The reader classification rests on client names.** A Codex CLI session and the ChatGPT desktop app are both
  "OpenAI" here. The writer classification rests on file paths.

## Answer

Integration adds reach, not only volume. About three in ten chosen reads crossed vendors, and for OpenAI's tools
the cross-vendor record was most of what they read. The script is reproducible from the query log; it lived in the
steward's scratchpad, and the counts above are its output.
