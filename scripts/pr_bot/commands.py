"""Parse line-based Prow-style slash commands from comments."""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Command:
    name: str
    arg: str = ""


_COMMAND_RE = re.compile(r"^/([A-Za-z0-9_-]+)(?:\s+(.*))?$")


def parse_commands(body: str) -> list[Command]:
    commands: list[Command] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for raw_line in (body or "").splitlines():
        line = raw_line.strip()
        if line.startswith("```") or line.startswith("~~~"):
            char = line[0]
            length = len(line) - len(line.lstrip(char))
            if not in_fence:
                in_fence = True
                fence_char = char
                fence_len = length
            elif (
                char == fence_char
                and length >= fence_len
                and not line[length:].strip()
            ):
                in_fence = False
            continue
        if in_fence:
            continue
        if line.startswith(">"):
            continue
        match = _COMMAND_RE.match(line)
        if not match:
            continue
        name = match.group(1).lower()
        arg = (match.group(2) or "").strip().lower()

        if name == "lgtm":
            if arg in ("", "no-issue"):
                commands.append(Command("lgtm", arg))
            elif arg == "cancel":
                commands.append(Command("lgtm-cancel"))
        elif name == "remove-lgtm":
            if not arg:
                commands.append(Command("lgtm-cancel"))
        elif name == "approve":
            if arg in ("", "no-issue"):
                commands.append(Command("approve", arg))
            elif arg == "cancel":
                commands.append(Command("approve-cancel"))
        elif name == "remove-approve":
            if not arg:
                commands.append(Command("approve-cancel"))
        elif name == "hold":
            if not arg:
                commands.append(Command("hold"))
            elif arg == "cancel":
                commands.append(Command("unhold"))
        elif name in ("unhold", "remove-hold"):
            if not arg:
                commands.append(Command("unhold"))
        elif name == "cc":
            for user in _users(arg):
                commands.append(Command("cc", user))
        elif name == "assign":
            for user in _users(arg):
                commands.append(Command("assign", user))
    return commands


_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_-])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?![A-Za-z0-9_/-])"
)


def _users(arg: str) -> list[str]:
    # When @mentions are present, ignore the surrounding prose so
    # "/cc @alice @bob please take a look" only targets alice and bob.
    if "@" in arg:
        # If the argument contains '@' but no valid mention (e.g. @org/team or
        # @foo_bar), do not fall back to treating the tokens as usernames.
        candidates = [m.lower() for m in _MENTION_RE.findall(arg)]
    else:
        candidates = arg.replace(",", " ").split()
    users = []
    for part in candidates:
        user = part.lstrip("@").strip().lower()
        if user and user not in users:
            users.append(user)
    return users
