"""Typed allowlist for commands accepted from a linked phone."""

from dataclasses import dataclass
from typing import Literal

CommandName = Literal["help", "status", "ask", "unlink", "stop", "optout", "unknown"]
CommandScope = Literal["read", "inference", "link_management"]


@dataclass(frozen=True, slots=True)
class CommandSpec:
    name: Literal["help", "status", "ask", "unlink", "stop", "optout"]
    scope: CommandScope
    usage: str
    description: str
    exact_confirmation: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    name: CommandName
    argument: str
    scope: CommandScope | None = None


COMMANDS: dict[str, CommandSpec] = {
    "help": CommandSpec("help", "read", "/help", "show available commands"),
    "status": CommandSpec("status", "read", "/status", "show link and queue status"),
    "ask": CommandSpec("ask", "inference", "/ask <question>", "ask the workspace assistant"),
    "unlink": CommandSpec(
        "unlink",
        "link_management",
        "/unlink confirm",
        "disconnect this phone and cancel queued messages",
        exact_confirmation="confirm",
    ),
    "stop": CommandSpec(
        "stop",
        "link_management",
        "/stop",
        "opt out immediately and cancel queued replies",
    ),
    "optout": CommandSpec(
        "optout",
        "link_management",
        "/optout",
        "opt out immediately and cancel queued replies",
    ),
}


def parse_command(text: str) -> ParsedCommand:
    normalized = text.strip()
    if not normalized.startswith("/"):
        return ParsedCommand("ask", normalized, "inference")
    parts = normalized.split(maxsplit=1)
    name = parts[0][1:].lower()
    argument = parts[1].strip() if parts[1:] else ""
    spec = COMMANDS.get(name)
    if spec is None or (spec.exact_confirmation and argument != spec.exact_confirmation):
        return ParsedCommand("unknown", "")
    if spec.name in {"help", "status"} and argument:
        return ParsedCommand("unknown", "")
    if spec.name == "ask" and not argument:
        return ParsedCommand("help", "", "read")
    return ParsedCommand(spec.name, argument, spec.scope)


def help_lines() -> list[str]:
    return [f"{spec.usage} - {spec.description}" for spec in COMMANDS.values()]
