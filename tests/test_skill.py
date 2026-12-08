"""The Claude Code skill that ships with graylog-mcp: well formed, in step with the tools, installable."""

from __future__ import annotations

import re

import pytest

from graylog_mcp.__main__ import main
from graylog_mcp.setup import skill

TEXT = (skill.source() / skill.NAME / "SKILL.md").read_text(encoding="utf-8")


def test_the_skill_has_the_frontmatter_claude_code_needs():
    head = re.match(r"---\nname: (\S+)\ndescription: (.+)\n---\n", TEXT)
    assert head and head.group(1) == skill.NAME
    assert "operation" in head.group(2) and len(head.group(2)) < 1024


def test_the_skill_carries_no_secret():
    assert not re.search(r"(token|password|secret)\s*[=:]\s*\S{6,}", TEXT, re.I)


def test_install_copies_it_and_replaces_an_older_copy(tmp_path):
    first = skill.install(tmp_path)
    assert first == tmp_path / skill.NAME and (first / "SKILL.md").read_text(encoding="utf-8") == TEXT
    (first / "SKILL.md").write_text("old", encoding="utf-8")
    (first / "stale.md").write_text("left over", encoding="utf-8")
    skill.install(tmp_path)
    assert (first / "SKILL.md").read_text(encoding="utf-8") == TEXT and not (first / "stale.md").exists()
    assert not (tmp_path / f"{skill.NAME}.new").exists()


def test_install_leaves_other_skills_alone(tmp_path):
    other = tmp_path / "mine"
    other.mkdir()
    (other / "SKILL.md").write_text("keep", encoding="utf-8")
    skill.install(tmp_path)
    assert (other / "SKILL.md").read_text(encoding="utf-8") == "keep"


def test_the_default_folder_follows_claude_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert skill.skills_dir() == tmp_path / "cfg" / "skills"
    monkeypatch.chdir(tmp_path)
    assert skill.skills_dir(project=True) == tmp_path / ".claude" / "skills"


def test_the_command_installs_and_prints_where(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert main(["skill", "install"]) == 0
    assert (tmp_path / "cfg" / "skills" / skill.NAME / "SKILL.md").is_file()
    assert str(tmp_path / "cfg" / "skills" / skill.NAME) in capsys.readouterr().out
    assert main(["skill", "path"]) == 0
    assert skill.NAME in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["skill", "install", "--project", "--dir", str(tmp_path)])
