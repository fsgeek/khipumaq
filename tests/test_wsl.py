from khipumaq import wsl


def test_windows_path_converts_mounted_drive_path():
    assert wsl.windows_path("/mnt/c/Users/u/.codex/x.jsonl") == (
        r"C:\Users\u\.codex\x.jsonl"
    )


def test_windows_path_leaves_non_mounted_path_unchanged():
    path = "/home/u/.codex/x.jsonl"

    assert wsl.windows_path(path) == path


def test_sources_include_profile_clients_and_each_cowork_projects_tree(tmp_path):
    profile = tmp_path / "windows-profile"
    cowork = (
        profile
        / "AppData"
        / "Roaming"
        / "Claude"
        / "local-agent-mode-sessions"
    )
    projects = [
        cowork / "task-b" / "outputs" / "work" / ".claude" / "projects",
        cowork / "task-a" / ".claude" / "projects",
    ]
    for path in projects:
        path.mkdir(parents=True)

    expected = [
        (profile / ".claude" / "projects", profile / ".codex" / "sessions", None)
    ]
    expected.extend((path, None, "cowork") for path in sorted(projects))

    assert list(wsl.sources(profile)) == expected


def test_windows_profile_returns_none_without_wsl_interop(monkeypatch):
    monkeypatch.setattr(wsl.Path, "exists", lambda path: False)
    monkeypatch.setattr(
        wsl,
        "_run",
        lambda *argv: (_ for _ in ()).throw(
            AssertionError("Windows interop must not be invoked")
        ),
    )

    assert wsl.windows_profile() is None


def test_windows_executables_are_found_in_system32_when_systemd_leaves_them_off_path(monkeypatch, tmp_path):
    """The nightly sweep runs under systemd, whose PATH has no /mnt/c/WINDOWS/system32:
    from late September to 2026-12-16 every Windows session was skipped, silently
    (cmd.exe for the profile, then reg.exe for the machine id)."""
    system32 = tmp_path / "system32"
    system32.mkdir()
    for name in ("cmd.exe", "reg.exe"):
        (system32 / name).write_text("")
    monkeypatch.setattr(wsl.shutil, "which", lambda name: None)
    monkeypatch.setattr(wsl, "SYSTEM32_DIRS", (tmp_path / "missing", system32))
    assert wsl.windows_exe("cmd.exe") == str(system32 / "cmd.exe")
    assert wsl.windows_exe("reg.exe") == str(system32 / "reg.exe")
    calls = []
    monkeypatch.setattr(wsl.subprocess, "run", lambda argv, **kw: calls.append(argv) or type("R", (), {"stdout": ""})())
    wsl._run("reg.exe", "query")
    assert calls == [(str(system32 / "reg.exe"), "query")]


def test_the_sweep_says_when_it_is_on_wsl_but_cannot_reach_windows(monkeypatch, capsys, isolated_database):
    from uuid import uuid4

    from khipumaq import cli, health
    db, _ = isolated_database
    host = f"h-{uuid4().hex[:8]}"
    monkeypatch.setattr(wsl, "windows_profile", lambda: None)
    monkeypatch.setattr(wsl, "on_wsl", lambda: True)
    assert cli._sweep_windows(db, since=None, host=host) == {}
    assert "windows: skipped" in capsys.readouterr().out
    assert any(p.startswith(f"windows on {host}: skipped") for p in health.problems(db))
