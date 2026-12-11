#!/usr/bin/env python3
"""Reusable Codex project guards installed by ai-stack."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path


GENERIC_DOC_DIRS = {
    "superpowers",
    "skills",
    "templates",
    "plans",
    "notes",
    "scratch",
    "retro",
    "misc",
    "tmp",
}
DEFAULT_BRANCHES = {"main", "master"}
MAIN_EDIT_ALLOW = {".gitignore", "AGENTS.md", "README.md"}
CLAUDE_FILE_TOOLS = {"Edit", "Write", "NotebookEdit"}
# 受管数据目录(仓库相对路径,如脚本生成的测试夹具):应通过项目自身脚本重建,
# 绝不软链接。默认为空;需要保护此类目录的项目在此声明。macOS `ln -s` 会把
# 已存在的软链(指向目录)当作目标目录,在其解析出的目录内创建嵌套链接而非失败
# —— 这正是 "套娃" 嵌套自链的来源。
DATA_LINK_DIRS: tuple[str, ...] = ()


def deny(reason: str) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        },
        ensure_ascii=False,
    )


def repo_root(cwd: str | None, fallback: Path | None = None) -> Path:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.stdout.strip():
            return Path(result.stdout.strip()).resolve()
    except OSError:
        pass
    return (fallback or Path.cwd()).resolve()


def current_branch(cwd: str | None) -> str:
    try:
        return subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        return ""


def _resolve_git_path(value: str, cwd: str | None) -> Path:
    """Resolve a git rev-parse path output against the queried working directory.

    git may print paths (e.g. '.git') that are relative to the queried cwd,
    not to this hook's process cwd.
    """
    path = Path(value)
    if path.is_absolute():
        return path.resolve()
    return (Path(cwd or ".").resolve() / path).resolve()


def in_linked_worktree(cwd: str | None) -> bool:
    try:
        # Submodules are part of the superproject, not linked worktrees; their
        # git-dir/common-dir may compare unequal and would otherwise be
        # misclassified as an isolated worktree.
        if subprocess.run(
            ["git", "rev-parse", "--show-superproject-working-tree"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip():
            return False
        git_dir = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        common_dir = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        return bool(
            git_dir
            and common_dir
            and _resolve_git_path(git_dir, cwd) != _resolve_git_path(common_dir, cwd)
        )
    except OSError:
        return False


def patch_paths(patch: str) -> list[str]:
    """Extract target paths from an apply_patch body.

    Preserves absolute paths, dot-directories ('.claude/…') and '..' semantics
    so downstream checks resolve against the real target repository.
    '*** Move to:' destinations are included so move targets are validated too.
    """
    paths = []
    for line in patch.splitlines():
        match = re.match(r"\*\*\* (?:Update|Add|Delete|Move) File: (.+)$", line)
        if match:
            paths.append(match.group(1).strip())
            continue
        move_to = re.match(r"\*\*\* Move to: (.+)$", line)
        if move_to:
            paths.append(move_to.group(1).strip())
    return paths


def localize(path: str, root: Path) -> str | None:
    if path.startswith("/"):
        try:
            return Path(path).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            return None  # outside the repo root: not this repo's file, skip
    stripped = path[2:] if path.startswith("./") else path
    return stripped or "."


def check_patch(
    paths: list[str], branch: str, worktree: bool, root: Path
) -> str | None:
    relative_paths = [
        relative
        for relative in (localize(p, root) for p in paths)
        if relative is not None
    ]
    for relative in relative_paths:
        parts = relative.split("/")
        if len(parts) >= 3 and parts[0] == "docs" and parts[1] in GENERIC_DOC_DIRS:
            return deny(
                f"[docs-guard] '{relative}' uses generic docs directory "
                f"'docs/{parts[1]}/'; use a domain-specific directory."
            )
    if branch in DEFAULT_BRANCHES and not worktree:
        for relative in relative_paths:
            if (
                relative in MAIN_EDIT_ALLOW
                or relative.startswith("docs/")
                or relative.startswith(".codex/")
                or relative.startswith(".claude/")
            ):
                continue
            return deny(
                f"[worktree-edit-guard] branch='{branch}' cannot edit source "
                f"file '{relative}'; create an isolated worktree first."
            )
    return None


def worktree_path(command: str) -> str | None:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    # 匹配 `git worktree add <path>` 与 `git -C <dir> worktree add <path>` 两种形式
    for index in range(len(tokens) - 1):
        if tokens[index] != "worktree" or tokens[index + 1] != "add":
            continue
        position = index + 2
        while position < len(tokens):
            token = tokens[position]
            if token in {"-b", "-B", "--reason"}:
                position += 2
                continue
            if token.startswith("-"):
                position += 1
                continue
            return token
    return None


def looks_like_shell_write(command: str) -> bool:
    patterns = (
        r"\bsed\b[^;&|]*?\s-\w*i\w*(?:\s|$)",
        r"\bperl\b[^;&|]*?\s-\w*i\w*(?:\s|$)",
        r"(?:^|[;&|]\s*)(?:cp|mv|touch|mkdir|rm|tee|apply_patch)\b",
        r"(?:^|[;&|]\s*)git\s+apply\b",
        r"\bpython3?\s+-c\b",
        r"\bpython3?\s+-\s*<<",
        r"(?:^|[\d\s;&|(])>{1,2}(?!>)",
    )
    return any(re.search(pattern, command) for pattern in patterns)


def ignored_state_move_command(command: str, root: Path, cwd: str | None) -> bool:
    """Recognize a non-overwriting rename of ignored state, never source edits.

    Git ownership and ignore rules define the boundary; there is no per-project
    path allowlist. The caller remains responsible for user authorization and
    stopping writers before moving runtime state.
    """
    if not command or any(char in command for char in "$`;&|<>()\n\r"):
        return False
    try:
        tokens = shlex.split(command)
        if len(tokens) != 5 or tokens[:3] != ["mv", "-n", "--"]:
            return False
        if not all(_is_literal_dir(value) for value in tokens[3:]):
            return False
        root = root.resolve()
        paths = []
        for value in tokens[3:]:
            raw = Path(value)
            if ".." in raw.parts:
                return False
            path = raw if raw.is_absolute() else Path(cwd or root) / raw
            relative = path.relative_to(root)
            if not relative.parts or ".git" in relative.parts:
                return False
            current = root
            for part in relative.parts:
                current /= part
                if current.is_symlink():
                    return False
            paths.append(path)
        source, target = paths
        if not (source.is_file() or source.is_dir()) or target.exists() or not target.parent.is_dir():
            return False
        if source.stat().st_dev != target.parent.stat().st_dev:
            return False

        def git(*args, directory=root):
            options = ["--literal-pathspecs"] if args[0] == "ls-files" else []
            return subprocess.run(["git", *options, "-C", str(directory), *args],
                                  capture_output=True, text=True, check=False)

        for path in paths:
            owner = git("rev-parse", "--show-toplevel", directory=path.parent)
            if owner.returncode or Path(owner.stdout.strip()).resolve() != root:
                return False
        relative_paths = [path.relative_to(root).as_posix() for path in paths]
        tracked = git("ls-files", "--", *relative_paths)
        if tracked.returncode or tracked.stdout:
            return False
        for relative in relative_paths:
            candidate = relative + "/" if source.is_dir() else relative
            if git("check-ignore", "-q", "--", "./" + candidate).returncode != 0:
                return False
        if source.is_dir():
            for child in source.rglob("*"):
                if child.name == ".git" or child.is_symlink() or not (child.is_file() or child.is_dir()):
                    return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def acceptance_archive_command(command: str, root: Path, cwd: str | None) -> bool:
    """Allow only literal mkdir/tar creation inside the acceptance archive.

    No copy, extraction, removal, redirects, expansions or extra commands are
    admitted. Resolve every destination so a symlink cannot redirect a write
    into source files or another directory.
    """
    if not command or any(char in command for char in "$`;&|<>()\n\r"):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens or not all(_is_literal_dir(token) for token in tokens):
        return False

    def archive_destination(value: str, new_file: bool = False) -> bool:
        raw = Path(value)
        # mkdir -p creates intermediate components before walking '..'.
        if ".." in raw.parts:
            return False
        destination = raw if raw.is_absolute() else Path(cwd or root) / raw
        try:
            # Keep the expected archive root lexical: resolving it would allow
            # a symlink of .runtime-test or acceptance itself to escape.
            relative = destination.resolve().relative_to(root.resolve() / ".runtime-test/acceptance")
            if not relative.parts or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", relative.parts[0]):
                return False
            return not new_file or (
                len(relative.parts) >= 2 and not destination.exists() and not destination.is_symlink()
            )
        except (ValueError, OSError, RuntimeError):
            return False

    if tokens[:2] == ["mkdir", "-p"]:
        targets = tokens[2:]
        return bool(targets) and all(not t.startswith("-") and archive_destination(t) for t in targets)
    if len(tokens) >= 4 and tokens[0] == "tar" and tokens[1] in {"-cf", "-czf"}:
        if not archive_destination(tokens[2], new_file=True):
            return False
        sources = tokens[3:]
        if sources[0] == "-C":
            if len(sources) < 3:
                return False
            directory = Path(sources[1])
            directory = directory if directory.is_absolute() else Path(cwd or root) / directory
            if not directory.is_dir():
                return False
            sources = sources[2:]
        return bool(sources) and all(not source.startswith("-") for source in sources)
    return False


def tar_may_write(command: str) -> bool:
    """Recognize tar operations, retaining simple archive listing as read-only."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return False
    starts = [0] + [i + 1 for i, token in enumerate(tokens) if token and all(c in ";&|()\n" for c in token)]
    wrappers = {"env", "command", "builtin", "sudo", "nice", "nohup", "time"}
    found = False
    for start in starts:
        if start >= len(tokens):
            continue
        executable = Path(tokens[start]).name
        if executable == "tar":
            found = True
        elif executable in wrappers or "=" in tokens[start]:
            end = next((i - 1 for i in starts if i > start), len(tokens))
            found = found or any(Path(t).name == "tar" for t in tokens[start + 1:end])
    if not found:
        return False
    return not (
        (len(tokens) == 3 and Path(tokens[0]).name == "tar"
         and tokens[1] in {"-tf", "-tzf", "-tvf", "-tzvf", "-tvzf"})
        or (len(tokens) == 2 and Path(tokens[0]).name == "tar" and tokens[1] in {"--help", "--version"})
    )


def check_ln_data_link(command: str) -> str | None:
    """Block manual `ln -s` that (re)creates managed data-dir links.

    A manual `ln -s` to a configured data dir that already exists as a symlink
    would make macOS `ln` treat it as a target directory and create a nested
    link inside the resolved dir — the "套娃" nested self-link hazard. Data
    dirs are generated reproducibly, never linked.
    """
    if not DATA_LINK_DIRS:
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    if len(tokens) < 2 or tokens[0] != "ln" or not tokens[1].startswith("-s"):
        return None
    positional = [t for t in tokens[2:] if not t.startswith("-")]
    if len(positional) != 2:
        return None
    target = positional[1].rstrip("/")
    if any(target == name or target.endswith("/" + name) for name in DATA_LINK_DIRS):
        return deny(
            f"[data-link-guard] 禁止手动 'ln -s' 建数据链接(目标 '{target}')。"
            "受管数据目录应按项目生成流程本地重建,不应软链接;"
            "macOS ln -s 遇到已存在软链会把软链指向的目录当作目标目录,"
            "在其内创建嵌套链接(套娃)。"
        )
    return None


def check_worktree_merge(command: str, worktree: bool) -> str | None:
    """在 worktree 内执行 git merge 时拒绝;合并必须回到主工作区进行。

    规约:worktree 内容合并回主干(当前 session 初始进入的主工作区所在分支)前,
    必须先 Exit 当前 worktree、回到主工作区,再在主工作区执行合并;worktree 内
    不执行合并。覆盖 `git merge` 与 `git -C <path> merge` 两种形式。
    """
    if not worktree:
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    for index, token in enumerate(tokens):
        if token != "git":
            continue
        j = index + 1
        while j < len(tokens) and tokens[j] in {"-C", "-c", "--git-dir"}:
            j += 2
        if j < len(tokens) and tokens[j] == "merge":
            return deny(
                "[worktree-merge-guard] 在 worktree 内执行 'git merge' 被拒绝。"
                "按 Worktree 规约,worktree 内容合并回主干前必须先 Exit 当前 "
                "worktree、回到主工作区(当前 session 初始进入的目录),再在"
                "主工作区执行合并;worktree 内不执行合并。"
            )
    return None


def git_target_root(command: str, cwd: str | None, fallback: Path) -> Path:
    """`git -C <dir> ...` 指向其他仓库时,返回该仓库 root;否则回退 fallback。

    worktree-path-guard 应基于命令实际作用的仓库判断同级与命名前缀,而不是
    事件 cwd 所在的仓库,否则跨仓库 `-C` 场景会被误拒。
    """
    try:
        tokens = shlex.split(command)
    except ValueError:
        return fallback
    for index, token in enumerate(tokens):
        if token != "git":
            continue
        j = index + 1
        while j < len(tokens) and tokens[j] in {"-C", "-c"}:
            if tokens[j] == "-C" and j + 1 < len(tokens):
                dir_token = tokens[j + 1]
                raw = Path(dir_token).expanduser()
                p = raw if raw.is_absolute() else (Path(cwd or ".") / raw).resolve()
                if p.is_dir():
                    found = repo_root(str(p), fallback)
                    if found != fallback:
                        return found
            j += 2
    return fallback


def check_worktree_tool(tool_input: dict, root: Path) -> str | None:
    """卡控 Claude 的 Worktree 工具:worktree 必须与主项目同级。

    EnterWorktree 工具固定把 worktree 创建在 <repo>/.claude/worktrees/ 下,
    不满足规约,因此创建(name)一律拒绝,引导走 Bash 的 git worktree add;
    进入(path)现有 worktree 时校验同级且命名 '{root.name}-<slug>',拒绝
    .claude/worktrees/ 等主项目内部路径。
    """
    name = tool_input.get("name")
    if name:
        return deny(
            "[worktree-path-guard] Worktree 工具会在主项目内的 "
            f".claude/worktrees/ 创建 worktree '{name}',不满足规约。"
            "worktree 必须与主项目同级,请改用 Bash: "
            f"git worktree add ../{root.name}-<slug> -b <分支>"
        )
    path = tool_input.get("path")
    if not path:
        return None
    raw = str(path).strip()
    if not raw:
        return None
    p = Path(raw).expanduser().resolve()
    sibling_prefix = f"{root.name}-"
    valid = (
        p.parent == root.parent
        and p.name.startswith(sibling_prefix)
        and bool(re.fullmatch(r"[A-Za-z0-9._-]+", p.name))
    )
    if not valid:
        return deny(
            f"[worktree-path-guard] worktree '{raw}' 必须与主项目同级且命名 "
            f"'{root.name}-<slug>'。"
        )
    return None


def check_shell(
    command: str,
    root: Path,
    cwd: str | None,
    branch: str,
    worktree: bool,
    archive_command: str | None = None,
) -> str | None:
    blocked = check_worktree_merge(command, worktree)
    if blocked:
        return blocked
    blocked = check_ln_data_link(command)
    if blocked:
        return blocked
    raw = worktree_path(command)
    if raw:
        raw_path = Path(raw).expanduser()
        path = raw_path.resolve() if raw_path.is_absolute() else (Path(cwd or root) / raw_path).resolve()
        target_root = git_target_root(command, cwd, root)
        sibling_prefix = f"{target_root.name}-"
        valid = (
            path.parent == target_root.parent
            and path.name.startswith(sibling_prefix)
            and bool(re.fullmatch(r"[A-Za-z0-9._-]+", path.name))
        )
        if not valid:
            return deny(
                f"[worktree-path-guard] worktree '{raw}' must be a sibling "
                f"named '{target_root.name}-<short-slug>'."
            )
    if branch in DEFAULT_BRANCHES and not worktree and (
        looks_like_shell_write(command) or tar_may_write(command)
    ) and not acceptance_archive_command(archive_command or command, root, cwd) \
            and not ignored_state_move_command(archive_command or command, root, cwd):
        return deny(
            f"[worktree-edit-guard] branch='{branch}' blocks direct shell writes; "
            "create an isolated worktree before changing source files."
        )
    return None


def _is_literal_dir(token: str) -> bool:
    """True when token is a literal path (no shell expansion / metachars)."""
    return bool(token) and not any(ch in token for ch in "$`~*?[]{}")


def command_landing_dir(
    command: str, launch_cwd: str | None
) -> tuple[str | None, str | None, str | None]:
    """Return (landing_dir, trailing_command, deny_json) for a `cd` prefix.

    The Codex tool adapter only passes {'command': ...} (no workdir/cwd) and the
    event cwd stays at the task-start main. For such inputs the literal form
    `cd [--] <dir> && <single command>` is the only accepted way to relocate the
    command: shlex (with punctuation_chars) is used to identify outer-level
    operators; `$`, backticks and shell expansion in the directory, an unknown
    directory, a second `cd`, or any further outer operator / trailing dir
    switch are all denied because the hook must not guess where the rest of the
    command runs. A relative <dir> is resolved against launch_cwd (the real
    launch directory, i.e. the structured workdir/cwd when present), not the
    event cwd. Returns (None, None, None) when the command has no cd prefix.
    """
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return None, None, deny("[cd-guard] 命令无法解析,已拒绝。")
    if not tokens or tokens[0] != "cd":
        return None, None, None
    # shlex treats newlines as whitespace and would silently merge multiple
    # commands; the cd-prefix entry only promises a single literal command.
    if "\n" in command or "\r" in command:
        return None, None, deny(
            "[cd-guard] cd 前缀命令包含换行/回车,无法保证为单条命令,已拒绝。"
        )

    def reject(detail: str) -> tuple[None, None, str]:
        return None, None, deny(
            f"[cd-guard] {detail} 已拒绝;仅支持字面形式 "
            f"'cd [--] <目录> && <单条命令>'。"
        )

    index = 1
    if index < len(tokens) and tokens[index] == "--":
        index += 1
    elif index < len(tokens) and tokens[index].startswith("-"):
        return reject("cd 选项/短横线形式不受支持。")
    if index >= len(tokens):
        return reject("缺少 cd 目标目录。")
    dir_token = tokens[index]
    if not _is_literal_dir(dir_token):
        return reject("cd 目标含 $、反引号或 shell 展开,必须是字面目录。")
    index += 1
    if index >= len(tokens) or tokens[index] != "&&":
        return reject("cd 与命令之间必须使用单个 '&&'。")
    index += 1
    rest = tokens[index:]
    if not rest:
        return reject("cd 后缺少命令。")
    if rest[0] == "cd":
        return reject("存在后续目录切换(cd)。")
    if any(token in {"&&", "||", ";", "&", "|", "(", ")"} for token in rest):
        return reject("cd 之后存在其他外层控制运算符。")
    raw = Path(dir_token)
    if raw.is_absolute():
        resolved = raw.resolve()
    else:
        resolved = (Path(launch_cwd or ".") / raw).resolve()
    if not resolved.is_dir():
        return None, None, deny(
            f"[cd-guard] cd 目标 '{dir_token}' 不存在或不是目录,已拒绝。"
        )
    return str(resolved), shlex.join(rest), None


def effective_workdir(
    tool_input: dict, event_cwd: str | None
) -> tuple[str | None, str | None]:
    """Return (effective_cwd, deny_json) for a tool call.

    Shell tools may run in a directory that differs from the event cwd. Prefer
    tool_input.workdir (accepting tool_input.cwd for tools that use that field),
    falling back to the event cwd only when neither is present. Path expansion
    and relative resolution are based on the event cwd. An explicit directory
    that does not exist or is not a directory is denied outright -- never fall
    back to the event cwd and accidentally allow a write.
    """
    explicit = tool_input.get("workdir") or tool_input.get("cwd")
    if not explicit:
        return event_cwd, None
    raw = str(explicit).strip()
    if not raw:
        return event_cwd, None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path(event_cwd or ".") / path).resolve()
    else:
        path = path.resolve()
    if not path.is_dir():
        return None, deny(
            f"[workdir-guard] explicit working directory '{raw}' does not exist "
            "or is not a directory."
        )
    return str(path), None


def nearest_git_repo(
    path_value: str, base_cwd: str | None
) -> tuple[Path, Path] | None:
    """Find the Git repository owning a target path.

    Resolves the target first (following symlinks and '..'), then asks the
    nearest existing ancestor which repository it belongs to. Returns
    (repo_root, repo_relative_path) or None when the target is not inside any
    Git repository -- non-Git global config directories keep their editable
    semantics instead of being rejected as if they were on 'main'.
    """
    raw = Path(path_value).expanduser()
    if raw.is_absolute():
        resolved = raw.resolve()
    else:
        resolved = (Path(base_cwd or ".") / raw).resolve()
    search = resolved if resolved.exists() else resolved.parent
    while search and not search.exists():
        search = search.parent
    if search is None:
        return None
    probe = search if search.is_dir() else search.parent
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(probe),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    root = Path(result.stdout.strip()).resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return None
    return root, relative


def project_policy_applies(root: Path, event_cwd: str | None) -> bool:
    """Scope project policy to the active Git family or another managed project.

    A separate Git history (for example an application's data store) is not
    automatically part of the calling project. This is ownership, not a path
    allowlist: starting a task in that repository still protects its main.
    """
    def common_dir(cwd):
        result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"], cwd=cwd,
            capture_output=True, text=True, check=False,
        )
        return _resolve_git_path(result.stdout.strip(), str(cwd)) if result.returncode == 0 else None

    try:
        active = common_dir(event_cwd or Path.cwd())
        owner = root
        while True:
            if active is not None and common_dir(owner) == active:
                return True
            for name in ("AGENTS.md", "CLAUDE.md"):
                path = owner / name
                if path.is_file() and "<!-- ai-stack:begin " in path.read_text(encoding="utf-8"):
                    return True
            parent = subprocess.run(
                ["git", "rev-parse", "--show-superproject-working-tree"], cwd=owner,
                capture_output=True, text=True, check=False,
            ).stdout.strip()
            if not parent:
                return False
            parent_path = Path(parent).resolve()
            if parent_path == owner:
                return False
            owner = parent_path
    except (OSError, UnicodeError):
        return True  # An unreadable policy must not silently disable protection.


def check_patch_target(
    path_value: str, base_cwd: str | None, event_cwd: str | None = None
) -> str | None:
    """Check one patch/file target against the repository that really owns it."""
    found = nearest_git_repo(path_value, base_cwd)
    if found is None:
        return None
    root, relative = found
    if not project_policy_applies(root, event_cwd or base_cwd):
        return None
    branch = current_branch(str(root))
    worktree = in_linked_worktree(str(root))
    return check_patch([str(relative)], branch, worktree, root)


def handle_event(data: dict, project_root: Path | None = None) -> str | None:
    event = data.get("hook_event_name")
    cwd = data.get("cwd")
    if event == "Stop":
        root = repo_root(cwd, project_root)
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if status:
            print(
                "[commit-reminder] working tree has uncommitted changes:\n"
                f"{status}\n-> commit task-owned changes before ending; push is not automatic.",
                file=sys.stderr,
            )
        return None
    if event != "PreToolUse":
        return None
    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    if tool_name in {"Bash", "shell", "exec_command"}:
        command = str(tool_input.get("command") or tool_input.get("cmd") or "")
        # Structured workdir/cwd governs the launch directory, but a leading
        # `cd <dir> && <cmd>` prefix relocates the command: judge by the true
        # landing point so neither the event cache nor a structured dir can
        # cause a false allow.
        effective_cwd, workdir_deny = effective_workdir(tool_input, cwd)
        if workdir_deny:
            return workdir_deny
        landing, trailing, cd_deny = command_landing_dir(
            command, effective_cwd or cwd
        )
        if cd_deny:
            return cd_deny
        if landing is not None:
            effective_cwd = landing
            branch = current_branch(effective_cwd)
            worktree = in_linked_worktree(effective_cwd)
            root = repo_root(effective_cwd, project_root)
            if not project_policy_applies(root, cwd):
                branch = ""
            # Check the original command (so the redirect/write heuristic still
            # sees the real source text) and the extracted trailing command (so
            # data-link etc. act on what actually runs in the landing dir).
            # Either denial rejects; neither message echoes the command.
            blocked = check_shell(command, root, effective_cwd, branch, worktree, archive_command=trailing)
            if blocked:
                return blocked
            return check_shell(trailing, root, effective_cwd, branch, worktree)
        else:
            if effective_cwd is None:
                effective_cwd = cwd
            # Cached event metadata must never override the actual repository.
            branch = current_branch(effective_cwd)
            worktree = in_linked_worktree(effective_cwd)
        root = repo_root(effective_cwd, project_root)
        if not project_policy_applies(root, cwd):
            branch = ""
        return check_shell(command, root, effective_cwd, branch, worktree)
    if tool_name in {"Worktree", "worktree"}:
        effective_cwd, workdir_deny = effective_workdir(tool_input, cwd)
        if workdir_deny:
            return workdir_deny
        if effective_cwd is None:
            effective_cwd = cwd
        root = repo_root(effective_cwd, project_root)
        return check_worktree_tool(tool_input, root)
    if tool_name in {"apply_patch", "ApplyPatch"}:
        patch = str(
            tool_input.get("command")
            or tool_input.get("input")
            or tool_input.get("patch")
            or ""
        )
        effective_cwd, workdir_deny = effective_workdir(tool_input, cwd)
        if workdir_deny:
            return workdir_deny
        if effective_cwd is None:
            effective_cwd = cwd
        for target in patch_paths(patch):
            blocked = check_patch_target(target, effective_cwd, cwd)
            if blocked:
                return blocked
        return None
    if tool_name in CLAUDE_FILE_TOOLS:
        file_path = str(
            tool_input.get("file_path")
            or tool_input.get("notebook_path")
            or tool_input.get("path")
            or ""
        )
        if not file_path:
            return None
        effective_cwd, workdir_deny = effective_workdir(tool_input, cwd)
        if workdir_deny:
            return workdir_deny
        if effective_cwd is None:
            effective_cwd = cwd
        return check_patch_target(file_path, effective_cwd, cwd)
    return None


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return
    result = handle_event(data)
    if result:
        print(result)


if __name__ == "__main__":
    main()
