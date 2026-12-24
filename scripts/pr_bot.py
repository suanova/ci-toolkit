#!/usr/bin/env python3
"""Entry point for the pr-bot workflow scripts."""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pr_bot.gate import DEFAULT_OWN_CHECK_NAMES, evaluate_gate
from pr_bot.github_api import PRBotGitHub
from pr_bot.handler import handle_comment, handle_sync
from pr_bot.resolve import resolve_pr_number


def _write_outputs(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        for key, value in values.items():
            print(f"{key}={value}")
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def _load_event() -> dict:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in ("resolve", "handle-comment", "sync", "gate"):
        print(
            "usage: pr_bot.py <resolve|handle-comment|sync|gate>",
            file=sys.stderr,
        )
        return 2
    command = argv[0]
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    api_url = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
    event = _load_event()

    if command == "resolve":
        api = PRBotGitHub(token, repo, api_url)
        number = resolve_pr_number(api, event_name, event, repo)
        _write_outputs({"pr_number": str(number) if number else ""})
        return 0

    number = int(os.environ.get("PR_NUMBER") or 0)
    if not number:
        api = PRBotGitHub(token, repo, api_url)
        number = resolve_pr_number(api, event_name, event, repo)
    if not number:
        return 0

    if command == "handle-comment":
        api = PRBotGitHub(token, repo, api_url)
        handle_comment(api, event)
        return 0
    if command == "sync":
        api = PRBotGitHub(token, repo, api_url)
        action = str(event.get("action") or "")
        handle_sync(api, number, event_name, action, event=event)
        return 0
    if command == "gate":
        # Reads/comments use github.token; only the merge needs the App token
        # (a GITHUB_TOKEN merge push does not trigger main-branch workflows).
        api = PRBotGitHub(token, repo, api_url)
        app_token = os.environ.get("PR_BOT_APP_TOKEN") or ""
        merge_api = PRBotGitHub(app_token, repo, api_url) if app_token else api
        own_names = [
            n.strip()
            for n in (os.environ.get("PR_BOT_OWN_CHECKS") or "").split(",")
            if n.strip()
        ] or list(DEFAULT_OWN_CHECK_NAMES)
        skip_checks = (os.environ.get("PR_BOT_SKIP_CHECKS") or "").lower() == "true"
        evaluate_gate(
            api,
            number,
            current_run_id=os.environ.get("GITHUB_RUN_ID", ""),
            skip_checks=skip_checks,
            own_check_names=own_names,
            merge_api=merge_api,
        )
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
