"""Is every source being read, and did the backup succeed?

From late September to 2026-12-16 the nightly sweep skipped every Windows
session without a word, and from March Gemini CLI's new .jsonl sessions went
unread. The startup sentence's freshness check saw neither, because it looked
at the newest episode overall, which busy sources kept fresh.

So each sweep asks, per source, whether the newest file on disk that changed
before the sweep began was read: a reader that opens a file writes its first
line to `raw`, so the check is one key lookup. This catches a dead timer, a
missing executable and a changed file format alike, and it doesn't fire for a
file with nothing to ingest (a prompt with no reply is still read). Results go
to the `health` collection, one document per machine and source, which every
machine's server reads for its startup sentence. The sweep and the backup also
record that they ran; one silent for STALE_HOURS is a problem too.
"""
import re
from datetime import UTC, datetime
from pathlib import Path

from khipumaq import index
from khipumaq.ingest import raw_key

STALE_HOURS = 36
LIVENESS = ("sweep", "backup")
# Per source, the files that are transcripts: narrow enough to skip caches and
# memory files kept beside them, broad enough that a changed format still counts
# (Gemini's chats/ in any extension).
PATTERNS = {
    "claude": ("*/*.jsonl",), "windows-claude": ("*/*.jsonl",), "cowork": ("*/*.jsonl",),
    "codex": ("**/*.jsonl",), "windows-codex": ("**/*.jsonl",),
    "grok": ("*/*/*.jsonl",),
    "gemini": ("*/chats/*",),
    "antigravity": ("brain/*/.system_generated/logs/*.jsonl",),
}


def _iso(when):
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _collection(db):
    if not db.has_collection(index.HEALTH):
        db.create_collection(index.HEALTH)
    return db.collection(index.HEALTH)


def record(db, host, source, ok, detail=None, now=None, **extra):
    """Replace this machine's record for `source`."""
    key = re.sub(r"[^A-Za-z0-9_\-:.]", "_", f"{host}:{source}")
    doc = {"_key": key, "host": host, "source": source, "ok": bool(ok), "detail": detail,
           "checked_at": _iso(now or datetime.now(UTC)), **extra}
    _collection(db).insert(doc, overwrite=True)
    return doc


def newest_file(roots, before, patterns=("**/*.jsonl",)):
    """(mtime, path) of the newest file matching `patterns` under `roots`
    changed before `before` (epoch seconds), or None."""
    best = None
    for root in roots:
        if not root or not Path(root).is_dir():
            continue
        for f in (f for pattern in patterns for f in Path(root).glob(pattern)):
            if f.is_file():
                mtime = f.stat().st_mtime
                if mtime < before and (best is None or mtime > best[0]):
                    best = (mtime, f)
    return best


def check_source(db, host, source, roots, before, canonical=str):
    """Record whether the newest file under `roots` was read. None when the
    source has no files at all."""
    found = newest_file(roots, before, PATTERNS.get(source, ("**/*.jsonl",)))
    if found is None:
        return None
    mtime, path = found
    name, changed = canonical(path), _iso(datetime.fromtimestamp(mtime, UTC))
    read = db.has_collection(index.RAW) and db.collection(index.RAW).has(raw_key(host, name, 0))
    detail = None if read else f"its newest file ({name}, changed {changed[:10]}) was never read"
    return record(db, host, source, read, detail, newest_file=name, newest_changed=changed)


def problems(db, now=None):
    """Plain sentences, one per problem: a source whose newest file wasn't
    read, a failed backup, or a sweep or backup silent for STALE_HOURS."""
    if not db.has_collection(index.HEALTH):
        return []
    now = now or datetime.now(UTC)
    out = []
    for d in db.collection(index.HEALTH).all():
        if not d.get("ok"):
            out.append(f"{d['source']} on {d['host']}: {d.get('detail') or 'failed'}")
        elif d["source"] in LIVENESS:
            age = (now - datetime.fromisoformat(d["checked_at"].replace("Z", "+00:00"))).total_seconds() / 3600
            if age > STALE_HOURS:
                out.append(f"no {d['source']} on {d['host']} since {d['checked_at'][:10]}")
    return sorted(out)
