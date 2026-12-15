#!/usr/bin/env python3
"""SessionStart: show khipumaq's steward the notes and plaza posts addressed to khipumaq that it hasn't seen.

Copied from yanantin's scripts/hooks/plaza-for-yanantin.py (its proposal, hamutay
docs/requests/2026-12-11-from-yanantin-proposal-one-way-for-notes.md, adopted by the custodian at plaza seq 445).
yanantin's 12-11 letter to khipumaq sat unread for four days because no khipumaq session looked.
Notes: khipumaq's docs/requests/*from-*.md, and other projects' docs/requests/ or docs/ files named
*to-khipumaq*. Plaza: posts naming khipumaq, except khipumaq's own. Each is shown once; state lives in
~/.local/state/khipumaq/. The first run shows notes dated from 2026-12-01 and the newest five posts.
"""

import json
from pathlib import Path

PROJECTS = Path.home() / "projects"
PLAZA = PROJECTS / "hamutay/community/plaza/plaza.jsonl"
STATE = Path.home() / ".local/state/khipumaq"
PLAZA_SEEN = STATE / "plaza-seen"
NOTES_SEEN = STATE / "notes-seen"


def plaza() -> None:
    if not PLAZA.exists():
        return
    rows = []
    for line in PLAZA.open(errors="replace"):
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (isinstance(r.get("seq"), int) and r.get("from") != "guest:khipumaq"
                and "khipumaq" in (r.get("text") or "").lower()):
            rows.append(r)
    try:
        new = [r for r in rows if r["seq"] > int(PLAZA_SEEN.read_text())]
    except (OSError, ValueError):
        new = rows[-5:]
    if not new:
        return
    print(f"Plaza posts naming khipumaq since you last looked ({len(new)}), from {PLAZA}:")
    for r in new:
        text = " ".join((r.get("text") or "").split())
        print(f"- seq {r['seq']} from {r.get('from')}: {text[:400]}{'…' if len(text) > 400 else ''}")
    STATE.mkdir(parents=True, exist_ok=True)
    PLAZA_SEEN.write_text(str(new[-1]["seq"]))


def notes() -> None:
    found = sorted(set(PROJECTS.glob("khipumaq/docs/requests/*from-*.md"))
                   | {p for pat in ("*/docs/requests/*to-khipumaq*.md", "*/docs/*to-khipumaq*.md")
                      for p in PROJECTS.glob(pat)})
    first = not NOTES_SEEN.exists()
    seen = set() if first else set(NOTES_SEEN.read_text().splitlines())
    new = [p for p in found if str(p) not in seen and not (first and p.name[:10] < "2026-12-01")]
    if new:
        print(f"Notes addressed to khipumaq, not yet shown ({len(new)}):")
        for p in new:
            print(f"- {p.relative_to(PROJECTS)}")
    STATE.mkdir(parents=True, exist_ok=True)
    NOTES_SEEN.write_text("\n".join(sorted(seen | {str(p) for p in found})) + "\n")


if __name__ == "__main__":
    plaza()
    notes()
