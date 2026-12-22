"""CLI5: the agent skill, its generated reference, and `featherfoley skill install`."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from featherfoley import cli, skill
from featherfoley.commands import COMMANDS
from featherfoley.fx.modules import describe_registry
from typer.testing import CliRunner

#: CLI commands that run nothing from the command layer.
CLI_ONLY = {"serve", "mcp", "skill install", "skill uninstall", "skill show"}


def _invoke(*args: str) -> Any:
    return CliRunner().invoke(cli.app, list(args))


def test_every_command_is_reachable_from_the_cli() -> None:
    cmds = skill.cli_commands()
    runs = {name for c in cmds for name in c.runs}
    assert runs == set(COMMANDS)
    unmapped = {c.words for c in cmds if not c.runs}
    assert unmapped == CLI_ONLY


def test_the_reference_covers_every_command_option_and_module() -> None:
    ref = skill.build_reference()
    for c in skill.cli_commands():
        assert f"### `{c.words}`" in ref
        for p in c.command.params:
            if p.name in skill.COMMON_OPTIONS:
                continue
            if getattr(p, "hidden", False):
                assert f"`{p.opts[0]}`" not in ref
                continue
            label = f"`{p.opts[0]}`" if p.param_type_name == "option" else f"`{p.name.upper()}`"
            assert label in ref, (c.words, label)
    for m in describe_registry()["modules"]:
        assert f"### `{m['type']}` (version {m['version']}" in ref
    # Names the CLI and the command layer disagree on come from the CLI, not a guess.
    assert "### `roots add`" in ref and "Runs `roots_add`" in ref
    assert "`IndexFilesResult`" in ref  # nested result shapes are listed too


def test_skill_md_names_only_real_commands_and_options() -> None:
    text = skill.skill_text()
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert front, "SKILL.md starts with YAML front matter"
    assert "name: featherfoley" in front.group(1)
    assert "description: " in front.group(1)

    cmds = skill.cli_commands()
    words = {c.words for c in cmds}
    options = {o for c in cmds for p in c.command.params for o in [*p.opts, *p.secondary_opts]}
    for m in re.finditer(r"featherfoley ((?:[a-z]+)(?: [a-z]+)?)", text):
        first, *rest = m.group(1).split(" ")
        assert (
            first in words or m.group(1) in words or any(w.startswith(first + " ") for w in words)
        ), m.group(0)
    for opt in set(re.findall(r"(?<![\w-])(--[a-z][a-z-]+|-[a-z]\b)", text)):
        assert opt in options, opt


def test_install_writes_the_skill_and_updates_it(tmp_path: Path) -> None:
    res = _invoke("skill", "install", "--dir", str(tmp_path), "--json")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    target = tmp_path / "featherfoley"
    assert out["path"] == str(target) and out["updated"] is False
    assert (target / "SKILL.md").read_text("utf-8") == skill.skill_text()
    assert "# FeatherFoley command reference" in (target / "reference.md").read_text("utf-8")

    (target / "SKILL.md").write_text("old", encoding="utf-8")
    (target / "notes.md").write_text("mine", encoding="utf-8")
    again = json.loads(_invoke("skill", "install", "--dir", str(tmp_path), "--json").stdout)
    assert again["updated"] is True
    assert (target / "SKILL.md").read_text("utf-8") == skill.skill_text()
    assert (target / "notes.md").read_text("utf-8") == "mine"
    assert sorted(p.name for p in target.iterdir()) == ["SKILL.md", "notes.md", "reference.md"]


@pytest.mark.parametrize(
    ("agent", "project", "expected"),
    [
        ("claude", False, "home/.claude/skills/featherfoley"),
        ("codex", False, "home/.codex/skills/featherfoley"),
        ("codex", True, "proj/.agents/skills/featherfoley"),
        ("gemini", False, "home/.agents/skills/featherfoley"),
        ("gemini", True, "proj/.agents/skills/featherfoley"),
        ("cursor", True, "proj/.agents/skills/featherfoley"),
    ],
)
def test_agent_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str, project: bool, expected: str
) -> None:
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "proj").mkdir()
    monkeypatch.chdir(tmp_path / "proj")
    assert skill.skill_dir(agent, project, None) == tmp_path / expected


def test_claude_config_dir_moves_the_user_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert skill.skill_dir("claude", False, None) == tmp_path / "cc" / "skills" / "featherfoley"


@pytest.mark.parametrize(
    "args",
    [
        ["skill", "install"],
        ["skill", "install", "vim"],
        ["skill", "install", "claude", "--dir", "x"],
    ],
)
def test_install_usage_errors(args: list[str]) -> None:
    res = _invoke(*args, "--json")
    assert res.exit_code == 2, res.output
    assert json.loads(res.stdout)["error"]["code"] == "usage"


def test_show_prints_markdown_even_when_piped() -> None:
    assert _invoke("skill", "show").stdout == skill.skill_text()
    assert _invoke("skill", "show", "--reference").stdout.startswith("# FeatherFoley command")


def test_uninstall_removes_only_the_skill_files(tmp_path: Path) -> None:
    assert _invoke("skill", "install", "--dir", str(tmp_path), "--json").exit_code == 0
    target = tmp_path / "featherfoley"
    (target / "notes.md").write_text("mine", encoding="utf-8")
    out = json.loads(_invoke("skill", "uninstall", "--dir", str(tmp_path), "--json").stdout)
    assert len(out["removed"]) == 2 and out["kept"] == [str(target / "notes.md")]
    assert sorted(p.name for p in target.iterdir()) == ["notes.md"]

    (target / "notes.md").unlink()
    _invoke("skill", "install", "--dir", str(tmp_path))
    assert _invoke("skill", "uninstall", "--dir", str(tmp_path)).exit_code == 0
    assert not target.exists()  # nothing else was in it

    gone = _invoke("skill", "uninstall", "--dir", str(tmp_path), "--json")
    assert gone.exit_code == 3, gone.output
    assert json.loads(gone.stdout)["error"]["code"] == "not_found"


def test_the_docs_copy_of_the_reference_is_current() -> None:
    copy = Path(__file__).parents[1] / skill.DOCS_COPY
    current = copy.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert (
        current == skill.build_reference()
    ), f"{skill.DOCS_COPY} is stale: run `uv run python -m featherfoley.skill {skill.DOCS_COPY}`"
