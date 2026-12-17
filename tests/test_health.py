"""khipumaq's own health check (2026-12-16): per machine and source, was the newest
file on disk read; did the backup succeed; has anything gone silent."""
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from khipumaq import health
from khipumaq.describe import sentence
from khipumaq.ingest import ingest_raw


def test_a_source_whose_newest_file_was_never_read_is_a_problem_until_it_is_read(isolated_database, tmp_path):
    db, _ = isolated_database
    host = f"h-{uuid4().hex[:8]}"
    old = tmp_path / "a" / "old.jsonl"
    old.parent.mkdir()
    old.write_text('{"x": 1}\n')
    os.utime(old, (1_700_000_000, 1_700_000_000))
    new = tmp_path / "a" / "new.jsonl"
    new.write_text('{"x": 2}\n')
    os.utime(new, (1_800_000_000, 1_800_000_000))
    later = tmp_path / "a" / "after-the-sweep-began.jsonl"
    later.write_text('{"x": 3}\n')
    os.utime(later, (1_900_000_000, 1_900_000_000))
    (tmp_path / "a" / "notes.md").write_text("not a transcript")

    doc = health.check_source(db, host, "codex", [tmp_path], before=1_850_000_000)
    assert doc["ok"] is False and doc["newest_file"] == str(new)
    assert any(p.startswith(f"codex on {host}: its newest file") for p in health.problems(db))

    ingest_raw(db, new, "codex", host=host)
    assert health.check_source(db, host, "codex", [tmp_path], before=1_850_000_000)["ok"] is True
    assert not any(host in p for p in health.problems(db))


def test_no_files_means_nothing_to_check(isolated_database, tmp_path):
    db, _ = isolated_database
    assert health.check_source(db, "h", "grok", [tmp_path / "missing", tmp_path], before=2e9) is None


def test_a_failed_backup_and_a_silent_sweep_are_problems(isolated_database):
    db, _ = isolated_database
    host, now = f"h-{uuid4().hex[:8]}", datetime(2026, 12, 16, 12, tzinfo=UTC)
    health.record(db, host, "backup", False, "restic: sftp connection closed", now=now)
    health.record(db, host, "sweep", True, now=now - timedelta(hours=health.STALE_HOURS + 1))
    found = [p for p in health.problems(db, now=now) if host in p]
    assert found == [f"backup on {host}: restic: sftp connection closed", f"no sweep on {host} since 2026-12-14"]
    health.record(db, host, "sweep", True, now=now)
    health.record(db, host, "backup", True, now=now)
    assert not any(host in p for p in health.problems(db, now=now))


def test_the_startup_sentence_names_problems_and_says_nothing_when_healthy():
    stats = {"episodes": 10, "newest": "2026-12-16T00:00:00Z", "labels": [{"label": "p", "count": 10}],
             "hosts": [{"host": "h", "count": 10}]}
    now = datetime(2026, 12, 16, 1, tzinfo=UTC)
    assert "health" not in sentence({**stats, "health": []}, now=now).lower()
    text = sentence({**stats, "health": ["gemini on h: its newest file (x) was never read"]}, now=now)
    assert "gemini on h: its newest file (x) was never read" in text and "health check reports problems" in text
