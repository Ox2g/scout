#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import shlex
import sys


ALLOWED_BRANCH = re.compile(
    r"^(?:feature|fix|experiment|refactor|docs|test|chore)/"
    r"[a-z0-9]+(?:-[a-z0-9]+)*$"
)
SHELL_SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}


def read_payload() -> dict:
    try:
        return json.load(sys.stdin)
    except (json.JSONDecodeError, TypeError):
        return {}


def tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def command_end(tokens: list[str], start: int) -> int:
    for index in range(start, len(tokens)):
        if tokens[index] in SHELL_SEPARATORS:
            return index
    return len(tokens)


def option_value(tokens: list[str], start: int, end: int, names: set[str]) -> str | None:
    for index in range(start, end):
        token = tokens[index]
        if token in names and index + 1 < end:
            return tokens[index + 1]
        for name in names:
            if name.startswith("--") and token.startswith(name + "="):
                return token[len(name) + 1 :]
            if name.startswith("-") and not name.startswith("--") and token.startswith(name):
                attached = token[len(name) :]
                if attached:
                    return attached
    return None


def git_subcommand(tokens: list[str], git_index: int, end: int) -> tuple[int, str] | None:
    index = git_index + 1
    while index < end:
        token = tokens[index]
        if token in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}:
            index += 2
            continue
        if token.startswith(("--git-dir=", "--work-tree=", "--namespace=")):
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        return index, token
    return None


def branch_command_target(tokens: list[str], start: int, end: int) -> str | None:
    args = tokens[start:end]
    positionals = [token for token in args if not token.startswith("-")]
    if any(token in {"-c", "-C", "--copy", "-m", "-M", "--move"} for token in args):
        return positionals[-1] if positionals else None

    non_creation_options = {
        "-d",
        "-D",
        "--delete",
        "-l",
        "--list",
        "-u",
        "--set-upstream-to",
        "--unset-upstream",
        "--show-current",
        "--contains",
        "--no-contains",
        "--merged",
        "--no-merged",
        "--points-at",
        "--edit-description",
        "--format",
        "--sort",
        "--column",
        "-a",
        "--all",
        "-r",
        "--remotes",
        "-v",
        "-vv",
    }
    if any(
        token in non_creation_options
        or any(token.startswith(option + "=") for option in non_creation_options if option.startswith("--"))
        or token.startswith("--color=")
        for token in args
    ):
        return None

    return positionals[0] if positionals else None


def worktree_command_target(tokens: list[str], start: int, end: int) -> str | None:
    args = tokens[start:end]
    explicit: str | None = None
    detached = False
    positionals: list[str] = []
    value_options = {"--reason"}
    flag_options = {
        "--force",
        "--no-force",
        "--quiet",
        "--no-quiet",
        "--checkout",
        "--no-checkout",
        "--lock",
        "--no-lock",
        "--orphan",
        "--no-orphan",
        "--no-detach",
        "--track",
        "--no-track",
        "--no-reason",
        "--guess-remote",
        "--no-guess-remote",
        "--relative-paths",
        "--no-relative-paths",
    }
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            positionals.extend(args[index + 1 :])
            break
        if token in value_options:
            if index + 1 >= len(args):
                return None
            index += 2
            continue
        if any(token.startswith(option + "=") for option in value_options):
            index += 1
            continue
        if token == "--detach":
            detached = True
            index += 1
            continue
        if token in flag_options or token.startswith("--track="):
            index += 1
            continue
        if token.startswith("-") and not token.startswith("--"):
            cluster = token[1:]
            for offset, option in enumerate(cluster):
                if option in {"f", "q"}:
                    continue
                if option == "d":
                    detached = True
                    continue
                if option in {"b", "B"}:
                    attached = cluster[offset + 1 :]
                    if attached:
                        explicit = attached
                    elif index + 1 < len(args):
                        explicit = args[index + 1]
                        index += 1
                    else:
                        return None
                    break
                return None
            index += 1
            continue
        if token.startswith("--"):
            return None
        positionals.append(token)
        index += 1

    if explicit is not None:
        return explicit
    if detached:
        return None
    if len(positionals) != 1:
        return None
    return positionals[0].rstrip("/").rsplit("/", 1)[-1]


def created_branch_names(command: str) -> list[str]:
    try:
        tokens = tokenize(command)
    except ValueError:
        return []

    names: list[str] = []
    for index, token in enumerate(tokens):
        if token != "git":
            continue
        end = command_end(tokens, index + 1)
        parsed = git_subcommand(tokens, index, end)
        if parsed is None:
            continue
        subcommand_index, subcommand = parsed
        args_start = subcommand_index + 1

        if subcommand in {"switch", "checkout"}:
            name = option_value(
                tokens,
                args_start,
                end,
                {
                    "-c",
                    "-C",
                    "-b",
                    "-B",
                    "--create",
                    "--force-create",
                    "--orphan",
                },
            )
        elif subcommand == "branch":
            name = branch_command_target(tokens, args_start, end)
        elif subcommand == "worktree" and args_start < end and tokens[args_start] == "add":
            name = worktree_command_target(tokens, args_start + 1, end)
        else:
            name = None

        if name is not None:
            names.append(name)
    return names


def deny(branch: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"分支名 '{branch}' 不符合共享命名规约。"
                "请使用 feature/、fix/、experiment/、refactor/、docs/、test/ 或 chore/，"
                "后接 kebab-case slug；禁止 codex/ 和 feat/。"
            ),
        }
    }


def main() -> None:
    payload = read_payload()
    if payload.get("hook_event_name") != "PreToolUse":
        return
    if payload.get("tool_name") not in {"Bash", "shell", "exec_command"}:
        return
    tool_input = payload.get("tool_input") or {}
    command = str(tool_input.get("command") or tool_input.get("cmd") or "")
    for branch in created_branch_names(command):
        if not ALLOWED_BRANCH.fullmatch(branch):
            print(json.dumps(deny(branch), ensure_ascii=False))
            return


if __name__ == "__main__":
    main()
