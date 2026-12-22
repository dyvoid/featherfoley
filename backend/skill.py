"""The agent skill (CLI5, ADR 0013): `SKILL.md` plus a command reference generated from the code.

`SKILL.md` (in `agent_skill/`) is written by hand: task-first recipes, not an API dump. The
reference next to it is generated at install time from three sources, so it cannot drift:
- the Typer app, for the CLI's own names, arguments and options (they do not all match the
  command layer's names: `roots add` runs `roots_add`, `roots list` runs `status`), and which
  command-layer commands each one runs (`cli._runs`);
- `COMMANDS`, for where each runs and the JSON shape of its result;
- the effects registry (`fx.modules.describe_registry`), for modules, parameters and presets.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePath
from typing import Any

import typer.main
from pydantic import BaseModel

# Typer vendors Click: its commands are not the `click` package's classes.
from typer._click.core import Command as ClickCommand
from typer._click.core import Parameter
from typer.core import TyperArgument, TyperGroup, TyperOption

from .commands import COMMANDS, EXIT_CODES, Command, CommandError

SKILL_NAME = "featherfoley"
SKILL_FILE = "SKILL.md"
REFERENCE_FILE = "reference.md"

#: Where each agent looks for skills: (under the home folder, under a project folder). Claude Code
#: reads its own folders; Codex reads `~/.codex/skills` for the user and `.agents/skills` in a
#: project; Gemini CLI and Cursor read the cross-agent `.agents/skills` in both. Agents move these
#: between releases: `--dir` covers the rest.
AGENT_SKILL_DIRS: dict[str, tuple[str, str]] = {
    "claude": (".claude/skills", ".claude/skills"),
    "codex": (".codex/skills", ".agents/skills"),
    "cursor": (".agents/skills", ".agents/skills"),
    "gemini": (".agents/skills", ".agents/skills"),
}

#: Options every command takes the same way; the reference describes them once.
#: The repository's copy of the reference; a test fails when it no longer matches the code.
DOCS_COPY = "docs/cli-reference.md"

COMMON_OPTIONS = frozenset({"as_json", "server", "config_file"})


def skill_text() -> str:
    """The hand-written SKILL.md shipped with the package."""
    return resources.files(__package__).joinpath("agent_skill", SKILL_FILE).read_text("utf-8")


# --- Install ------------------------------------------------------------------------------------


class SkillInstallResult(BaseModel):
    agent: str | None
    path: str
    files: list[str]
    updated: bool


def skill_dir(agent: str | None, project: bool, base: Path | None) -> Path:
    """The folder the skill goes in: `<base>/featherfoley`, the base given or the agent's."""
    if base is not None:
        return base / SKILL_NAME
    if agent is None:
        raise CommandError("usage", "Name an agent (claude, codex, cursor, gemini) or give --dir.")
    user_rel, project_rel = AGENT_SKILL_DIRS[agent]
    if project:
        return Path.cwd() / project_rel / SKILL_NAME
    if agent == "claude" and os.environ.get("CLAUDE_CONFIG_DIR"):
        # Claude Code keeps its user folder there when this is set.
        return Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills" / SKILL_NAME
    return Path.home() / user_rel / SKILL_NAME


def install(
    agent: str | None, project: bool = False, base: Path | None = None
) -> SkillInstallResult:
    """Write SKILL.md and a freshly generated reference.md. Installing again updates both (they
    are ours); other files in the folder are left alone."""
    target = skill_dir(agent, project, base)
    files = {SKILL_FILE: skill_text(), REFERENCE_FILE: build_reference()}
    updated = (target / SKILL_FILE).exists()
    try:
        target.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            tmp = target / f"{name}.{os.getpid()}.tmp"
            tmp.write_text(text, encoding="utf-8", newline="\n")
            os.replace(tmp, target / name)
    except OSError as exc:
        raise CommandError("failed", f"Could not write the skill to {target}: {exc}") from exc
    return SkillInstallResult(
        agent=agent,
        path=str(target),
        files=[str(target / n) for n in files],
        updated=updated,
    )


class SkillUninstallResult(BaseModel):
    path: str
    removed: list[str]
    kept: list[str]


def uninstall(
    agent: str | None, project: bool = False, base: Path | None = None
) -> SkillUninstallResult:
    """Remove the skill's two files, and its folder when nothing else is left in it. Files the
    user put there are kept, and so is the folder holding them."""
    target = skill_dir(agent, project, base)
    ours = [target / n for n in (SKILL_FILE, REFERENCE_FILE) if (target / n).is_file()]
    if not ours:
        raise CommandError("not_found", f"No FeatherFoley skill in {target}.")
    try:
        for f in ours:
            f.unlink()
        kept = sorted(str(p) for p in target.iterdir())
        if not kept:
            target.rmdir()
    except OSError as exc:
        raise CommandError("failed", f"Could not remove the skill from {target}: {exc}") from exc
    return SkillUninstallResult(path=str(target), removed=[str(f) for f in ours], kept=kept)


# --- Reference ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class CliCommand:
    """One leaf of the CLI: its words (`roots add`), Click command and the commands it runs."""

    words: str
    command: ClickCommand
    runs: tuple[str, ...]


def cli_commands() -> list[CliCommand]:
    """Every runnable CLI command, in help order, with the command-layer commands it runs."""
    from .cli import app

    out: list[CliCommand] = []

    def walk(cmd: ClickCommand, words: list[str]) -> None:
        if isinstance(cmd, TyperGroup):
            for name, sub in cmd.commands.items():
                walk(sub, [*words, name])
            return
        runs = tuple(getattr(cmd.callback, "__featherfoley_runs__", ()))
        out.append(CliCommand(" ".join(words), cmd, runs))

    walk(typer.main.get_command(app), [])
    return out


def _usage(c: CliCommand) -> str:
    parts = [f"featherfoley {c.words}"]
    for p in c.command.params:
        if isinstance(p, TyperArgument):
            name = (p.name or "").upper()
            name += "..." if p.nargs == -1 else ""
            parts.append(name if p.required else f"[{name}]")
    parts.append("[OPTIONS]")
    return " ".join(parts)


def _option_label(p: Parameter) -> str:
    if isinstance(p, TyperArgument):
        name = (p.name or "").upper()
        return f"`{name}`" + (" (required)" if p.required else "")
    assert isinstance(p, TyperOption)
    names = " / ".join(f"`{o}`" for o in [*p.opts, *p.secondary_opts])
    choices = getattr(p.type, "choices", None)
    if choices:
        names += " " + "\\|".join(str(c) for c in choices)
    elif not p.is_flag:
        names += f" {p.type.name.upper()}"
    if p.required:
        names += " (required)"
    if p.multiple:
        names += " (repeatable)"
    return names


def _help_line(text: str | None) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def _where(cmd: Command[Any, Any]) -> str:
    if cmd.writes and cmd.server:
        return (
            "changes the library; goes through the server serving it when one runs, else runs "
            "here"
        )
    if cmd.writes:
        return "changes the library; runs here, and is refused while a server serves it"
    if cmd.server:
        return "a running server answers when there is one, else it runs here"
    return "always runs here"


def _schema_type(s: dict[str, Any]) -> str:
    if "$ref" in s:
        return s["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in s:
        return " or ".join(_schema_type(x) for x in s["anyOf"])
    if "const" in s:
        return json.dumps(s["const"])
    if "enum" in s:
        return " \\| ".join(json.dumps(v) for v in s["enum"])
    t = s.get("type", "any")
    if t == "array":
        return f"list of {_schema_type(s.get('items', {}))}"
    if (
        t == "object"
        and "additionalProperties" in s
        and isinstance(s["additionalProperties"], dict)
    ):
        return f"map of {_schema_type(s['additionalProperties'])}"
    return {"null": "null", "object": "object"}.get(t, t)


def _model_tables(models: list[type[BaseModel]]) -> Iterator[str]:
    """Each result model and each model nested in one, named once, its fields as a list."""
    defs: dict[str, dict[str, Any]] = {}
    for m in models:
        schema = m.model_json_schema(mode="serialization")
        defs.update(schema.pop("$defs", {}))
        defs[schema.get("title", m.__name__)] = schema
    for name in sorted(defs):
        schema = defs[name]
        about = f": {_help_line(schema['description'])}" if schema.get("description") else ""
        yield f"`{name}`{about}\n"
        for field, fs in schema.get("properties", {}).items():
            meaning = f": {_help_line(fs['description'])}" if fs.get("description") else ""
            yield f"- `{field}` ({_schema_type(fs)}){meaning}"
        yield ""


def _fx_param_rows(props: dict[str, Any]) -> Iterator[str]:
    yield "| Parameter | Type | Range or values | Default | Unit | What it does |"
    yield "|---|---|---|---|---|---|"
    for name, ps in props.items():
        if "enum" in ps:
            values = ", ".join(json.dumps(v) for v in ps["enum"])
        elif "minimum" in ps or "maximum" in ps:
            values = f"{ps.get('minimum', '')} to {ps.get('maximum', '')}"
        else:
            values = ""
        default = json.dumps(ps["default"]) if "default" in ps else ""
        yield (
            f"| `{name}` | {_schema_type(ps)} | {values} | {default} | {ps.get('unit', '')} "
            f"| {_help_line(ps.get('description'))} |"
        )


def effects_reference() -> str:
    """The effect modules part of the reference, on its own (an MCP resource)."""
    return "\n".join(_fx_section()).rstrip() + "\n"


def _fx_section() -> Iterator[str]:
    from .commands_fx import _chain_file_schema
    from .fx.modules import describe_registry

    reg = describe_registry()
    yield "## Effect modules\n"
    yield (
        'A chain file is JSON: `{"version": 1, "modules": [...], "output_gain_db": 0}`. '
        'Each module is `{"id": <any unique name>, "type": <type>, "version": <version>, '
        '"params": {...}}`, plus `"enabled": false` to bypass it. Modules run in list order. '
        "Leave out a parameter to use its default.\n"
    )
    schema = _chain_file_schema()
    yield "Chain file fields:\n"
    yield from _fx_param_rows(schema["properties"])
    yield "\nModule entry fields:\n"
    yield from _fx_param_rows(schema["$defs"]["ModuleSpec"]["properties"])
    yield ""
    for m in reg["modules"]:
        length = " Changes the length of the sound." if m["changes_length"] else ""
        yield f"### `{m['type']}` (version {m['version']}, {m['category']}): {m['label']}\n"
        yield f"{_help_line(m['description'])}{length}\n"
        params = m["params"]
        if params.get("properties"):
            yield from _fx_param_rows(params["properties"])
            yield ""
        for def_name, d in params.get("$defs", {}).items():
            yield f"`{def_name}` fields:\n"
            yield from _fx_param_rows(d.get("properties", {}))
            yield ""
        if not params.get("properties"):
            yield "No parameters.\n"
        if m["presets"]:
            yield "Presets (use their `params` as they are, or as a starting point):\n"
            for p in m["presets"]:
                yield f"- {p['name']}: `{json.dumps(p['params'])}`"
            yield ""


def build_reference() -> str:
    """The command and module reference, from the code."""
    cmds = cli_commands()
    lines: list[str] = [
        "# FeatherFoley command reference",
        "",
        "Generated from the code: `featherfoley skill install` writes it next to SKILL.md for "
        "the installed version (reinstall after updating), and `docs/cli-reference.md` is the "
        f"repository's copy (`python -m featherfoley.skill {DOCS_COPY}` regenerates it). "
        "SKILL.md has the workflows; this file has every command, option, result field and "
        "effect module.",
        "",
        "## Output contract",
        "",
        "- Results go to stdout, progress and logs to stderr.",
        "- Output is JSON when stdout is not a terminal, or with `--json`; `--no-json` forces the "
        "table view. Every JSON result has an `execution` field: `server` (a running "
        "`featherfoley serve` answered) or `in-process`.",
        '- On failure stdout holds `{"error": {"code", "message"}}` and the exit code is:',
        "",
        "| Exit | Error codes |",
        "|---|---|",
    ]
    by_exit: dict[int, list[str]] = {}
    for code, status in EXIT_CODES.items():
        by_exit.setdefault(status, []).append(f"`{code}`")
    lines += [f"| {status} | {', '.join(codes)} |" for status, codes in sorted(by_exit.items())]
    lines += [
        "",
        "Options most commands take, described here once:",
        "",
        "- `--json` / `--no-json`: JSON or table output (default: JSON when piped).",
        "- `--server` / `--in-process`: where to run. Default: a `featherfoley serve` on this "
        "machine for the same library, if one runs (faster: the model is already loaded); "
        "else in this process. Library changes always go through that server when it runs.",
        "- `--config` / `-c` PATH: the config.toml to use.",
        "",
        "## Commands",
        "",
    ]
    results: list[type[BaseModel]] = []
    for c in cmds:
        lines.append(f"### `{c.words}`\n")
        lines.append(f"`{_usage(c)}`\n")
        lines.append(_help_line(c.command.help) + "\n")
        for i, name in enumerate(c.runs):
            cmd = COMMANDS[name]
            if i == 0:
                # The CLI prints the first command's result; later ones fill fields of it.
                result = cmd.result.__name__
                lines.append(f"Runs `{name}` ({_where(cmd)}). JSON result: `{result}`.\n")
                if cmd.result not in results:
                    results.append(cmd.result)
            else:
                lines.append(f"Then runs `{name}` ({_where(cmd)}).\n")
        rows = [
            p
            for p in c.command.params
            if p.name not in COMMON_OPTIONS and not getattr(p, "hidden", False)
        ]
        if rows:
            lines += ["| Argument or option | What it does |", "|---|---|"]
            for p in rows:
                default = ""
                if isinstance(p, TyperOption) and not p.is_flag and p.default not in (None, ()):
                    shown = (
                        json.dumps(p.default)
                        if p.default == ""
                        # The same on every machine: the docs copy is compared with it.
                        else (
                            PurePath(p.default).as_posix()
                            if isinstance(p.default, PurePath)
                            else str(p.default)
                        )
                    )
                    default = f" Default: `{shown}`."
                lines.append(
                    f"| {_option_label(p)} | {_help_line(getattr(p, 'help', None))}{default} |"
                )
            lines.append("")
    lines += ["## Result shapes", ""]
    lines += list(_model_tables(results))
    lines += list(_fx_section())
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str]) -> int:
    """`python -m featherfoley.skill PATH`: write the reference to PATH (UTF-8, LF), the way
    the repository's copy is regenerated."""
    if len(argv) != 1:
        print(f"usage: python -m featherfoley.skill {DOCS_COPY}", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(build_reference(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
