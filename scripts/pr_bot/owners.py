"""OWNERS parsing and hierarchical owner lookup."""

from __future__ import annotations

from dataclasses import dataclass, field
import sys


class OwnersParseError(ValueError):
    pass


@dataclass
class Owners:
    approvers: set[str] = field(default_factory=set)
    reviewers: set[str] = field(default_factory=set)

    def union(self, other: "Owners") -> "Owners":
        return Owners(
            approvers=self.approvers | other.approvers,
            reviewers=self.reviewers | other.reviewers,
        )

    @property
    def lgtm_capable(self) -> set[str]:
        return self.approvers | self.reviewers


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    out = []
    for i, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1].isspace():
                break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
    value = value.strip().lstrip("@")
    if not value:
        raise OwnersParseError("empty entry")
    if any(ch.isspace() for ch in value):
        raise OwnersParseError(f"invalid OWNERS entry: {value!r}")
    return value.lower()


def _inline_list(value: str) -> list[str]:
    value = value.strip()
    if not (value.startswith("[") and value.endswith("]")):
        raise OwnersParseError(f"invalid list value: {value!r}")
    inner = value[1:-1].strip()
    if not inner:
        return []
    return [_scalar(part) for part in inner.split(",")]


def parse_owners(text: str) -> Owners:
    """Parse the minimal OWNERS YAML subset used by suanova repos.

    ``emeritus_approvers`` is accepted but ignored (never counts as an
    approver or reviewer).
    """
    owners = Owners()
    current: str | None = None
    seen_keys: set[str] = set()
    for lineno, raw in enumerate(text.lstrip("﻿").splitlines(), 1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if "\t" in line:
            raise OwnersParseError(f"line {lineno}: tabs are not supported")
        stripped = line.strip()
        indented = line[:1].isspace()
        if stripped == "-" or stripped.startswith("- "):
            if current is None:
                raise OwnersParseError(f"line {lineno}: unexpected list item")
            item = stripped[1:].strip()
            if not item or item.startswith("["):
                raise OwnersParseError(f"line {lineno}: nested or empty list item is unsupported")
            value = _scalar(item)
            if current in ("approvers", "reviewers"):
                getattr(owners, current).add(value)
            continue
        if not indented:
            if ":" not in stripped:
                raise OwnersParseError(f"line {lineno}: expected 'key:'")
            key, rest = stripped.split(":", 1)
            key = key.strip()
            if key not in ("approvers", "reviewers", "emeritus_approvers"):
                raise OwnersParseError(f"line {lineno}: unsupported OWNERS key {key!r}")
            if key in seen_keys:
                raise OwnersParseError(f"line {lineno}: duplicate key {key!r}")
            seen_keys.add(key)
            current = key
            rest = rest.strip()
            if rest:
                values = _inline_list(rest)
                if current in ("approvers", "reviewers"):
                    getattr(owners, current).update(values)
                current = None
            continue
        raise OwnersParseError(f"line {lineno}: expected list item '- username'")
    return owners


def ancestor_dirs(path: str) -> list[str]:
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return ["."]
    dirs = ["."]
    for i in range(1, len(parts)):
        dirs.append("/".join(parts[:i]))
    return dirs


def owners_candidates(directory: str) -> list[str]:
    if directory in ("", "."):
        return ["OWNERS", ".github/OWNERS"]
    return [f"{directory}/OWNERS", f"{directory}/.github/OWNERS"]


def load_dir_owners(api, ref: str, directory: str, cache: dict | None = None) -> Owners:
    cache = cache if cache is not None else {}
    key = (ref, directory)
    if key in cache:
        return cache[key]
    for candidate in owners_candidates(directory):
        text = api.get_contents(candidate, ref)
        if text is None:
            continue
        try:
            parsed = parse_owners(text)
        except OwnersParseError as exc:
            # Vendored upstream trees (e.g. kubespray/OWNERS) use Prow fields
            # or layouts we do not support; ignore them and fall back to the
            # ancestors. Root OWNERS errors still fail closed.
            if directory in ("", "."):
                raise
            print(f"pr-bot: ignoring unsupported OWNERS {candidate}: {exc}", file=sys.stderr)
            break
        cache[key] = parsed
        return parsed
    cache[key] = Owners()
    return cache[key]


def owners_for_files(api, ref: str, files: list[str]) -> dict[str, Owners]:
    """Return the union of OWNERS for each file's directory and ancestors."""
    result: dict[str, Owners] = {}
    cache: dict = {}
    for path in files:
        merged = Owners()
        for directory in ancestor_dirs(path):
            merged = merged.union(load_dir_owners(api, ref, directory, cache))
        result[path] = merged
    return result


def union_owners(per_file: dict[str, Owners]) -> Owners:
    merged = Owners()
    for owners in per_file.values():
        merged = merged.union(owners)
    return merged
