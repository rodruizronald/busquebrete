"""Summarize what a pull request from the current branch would contain.

Read-only: it runs git and reads repository files, and never fetches, commits,
or pushes. Run ``git fetch origin main`` first so the base is current.

It answers the three questions the create-pr skill asks before opening a PR:

- **What changed.** Commits on the branch plus uncommitted and untracked work,
  all against the merge base with the base branch.
- **Whether tests are required.** Yes when a changed path matches the
  ``files:`` pattern of pre-commit's test hook (read from
  ``.pre-commit-config.yaml``, so the two cannot drift), or when any changed
  file is not Markdown.
- **Which docs to review.** The ``.claude/rules/`` files whose ``paths:``
  frontmatter matches a changed file, and every tracked Markdown file that
  mentions a changed path. Mentions of a deleted or renamed path are flagged
  as stale, because they now point at nothing.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE = "origin/main"
PRE_COMMIT_CONFIG = ".pre-commit-config.yaml"
TEST_HOOK_ID = "snapshot-regression"
RULES_DIR = ".claude/rules"
# Markdown under these prefixes is test data, not documentation.
NON_DOC_PREFIXES = ("tests/fixtures/",)
# New files here should be covered by some rule's ``paths:``.
RULE_COVERED_PREFIXES = ("src/", "scripts/", "migrations/")
MAX_LINES_PER_MENTION = 5
MAX_STATUS_LINES = 40


class ContextError(Exception):
    """A precondition failed; the message says what to do about it."""


@dataclass(frozen=True)
class Change:
    """One changed path. ``status`` is git's letter, or ``?`` for untracked."""

    status: str
    path: str
    old_path: str | None = None

    @property
    def stale_path(self) -> str | None:
        """A path this change removed from the tree, if any."""
        if self.status == "D":
            return self.path
        if self.status == "R":
            return self.old_path
        return None


@dataclass(frozen=True)
class Rule:
    path: str
    patterns: tuple[re.Pattern[str], ...]

    def matches(self, path: str) -> bool:
        return any(pattern.match(path) for pattern in self.patterns)


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise ContextError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def git_optional(repo: Path, *args: str) -> str | None:
    try:
        return git(repo, *args).strip()
    except ContextError:
        return None


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a rule's ``paths:`` glob, anchored at the repository root.

    ``**`` crosses directories; ``*`` and ``?`` stay inside one path segment.
    """
    parts: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(parts) + r"\Z")


def rule_globs(text: str) -> list[str]:
    """Return the ``paths:`` globs from a rule file's YAML frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    globs: list[str] = []
    in_paths = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("paths:"):
            in_paths = True
            continue
        item = re.match(r"""\s+-\s+["']?([^"']+?)["']?\s*$""", line)
        if in_paths and item:
            globs.append(item.group(1))
        elif line and not line[0].isspace():
            in_paths = False
    return globs


def load_rules(repo: Path) -> list[Rule]:
    rules: list[Rule] = []
    for path in sorted((repo / RULES_DIR).glob("*.md")):
        globs = rule_globs(path.read_text(encoding="utf-8"))
        if globs:
            rules.append(
                Rule(
                    path=path.relative_to(repo).as_posix(),
                    patterns=tuple(glob_to_regex(glob) for glob in globs),
                )
            )
    return rules


def hook_trigger(config_text: str) -> re.Pattern[str]:
    """Return the ``files:`` regex of pre-commit's test hook."""
    in_hook = False
    for line in config_text.splitlines():
        hook_id = re.match(r"\s*-\s+id:\s*(\S+)", line)
        if hook_id:
            in_hook = hook_id.group(1) == TEST_HOOK_ID
            continue
        files = re.match(r"""\s+files:\s*(['"])(.+)\1\s*$""", line)
        if in_hook and files:
            return re.compile(files.group(2))
    raise ContextError(
        f"{PRE_COMMIT_CONFIG} has no files: pattern for the {TEST_HOOK_ID} hook"
    )


def parse_name_status(output: str) -> list[Change]:
    changes: list[Change] = []
    for line in output.splitlines():
        if not line:
            continue
        fields = line.split("\t")
        status = fields[0][0]
        if status in "RC":
            changes.append(
                Change(status, fields[2], fields[1] if status == "R" else None)
            )
        else:
            changes.append(Change(status, fields[1]))
    return changes


def collect_changes(repo: Path, merge_base: str) -> list[Change]:
    """Committed, staged, and unstaged changes since the merge base, plus untracked."""
    changes = parse_name_status(git(repo, "diff", "--name-status", "-M", merge_base))
    untracked = git(repo, "ls-files", "--others", "--exclude-standard")
    changes += [Change("?", path) for path in untracked.splitlines() if path]
    return sorted(changes, key=lambda change: change.path)


def tests_required_by(changes: Iterable[Change], trigger: re.Pattern[str]) -> list[str]:
    """The changed paths that make running the test suite mandatory."""
    return [
        change.path
        for change in changes
        if trigger.search(change.path) or not change.path.endswith(".md")
    ]


def search_terms(path: str) -> list[str]:
    """The full path, and its last two components when that is shorter.

    Docs often cite a module relative to its package (``content/header.py``)
    rather than from the repository root.
    """
    parts = path.split("/")
    terms = [path]
    if len(parts) > 2:
        terms.append("/".join(parts[-2:]))
    return terms


def find_mentions(text: str, term: str) -> list[int]:
    pattern = re.compile(r"(?<![\w.-])" + re.escape(term) + r"(?![\w-])")
    return [
        number
        for number, line in enumerate(text.splitlines(), start=1)
        if pattern.search(line)
    ]


def doc_files(repo: Path) -> list[str]:
    return [
        path
        for path in git(repo, "ls-files", "*.md").splitlines()
        if path and not path.startswith(NON_DOC_PREFIXES)
    ]


def mentions_by_doc(
    repo: Path, changes: Sequence[Change]
) -> dict[str, list[tuple[str, list[int], bool]]]:
    """Map each doc to the changed paths it mentions: (path, lines, is_stale).

    A doc citing another doc that merely changed is not a lead, so changed
    Markdown is searched for only once its path has gone.
    """
    targets: list[tuple[str, bool]] = []
    for change in changes:
        if change.stale_path:
            targets.append((change.stale_path, True))
        if change.status != "D" and not change.path.endswith(".md"):
            targets.append((change.path, False))
    result: dict[str, list[tuple[str, list[int], bool]]] = {}
    for doc in doc_files(repo):
        file = repo / doc
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        for target, stale in targets:
            if target == doc:
                continue
            lines = sorted(
                {
                    line
                    for term in search_terms(target)
                    for line in find_mentions(text, term)
                }
            )
            if lines:
                result.setdefault(doc, []).append((target, lines, stale))
    return result


def render(repo: Path, base: str) -> str:
    if git_optional(repo, "rev-parse", "--verify", "--quiet", base) is None:
        raise ContextError(f"{base} does not exist; run `git fetch origin main` first")
    merge_base = git(repo, "merge-base", base, "HEAD").strip()
    behind, ahead = git(
        repo, "rev-list", "--left-right", "--count", f"{base}...HEAD"
    ).split()
    branch = git(repo, "branch", "--show-current").strip()
    remote, slash, base_branch = base.partition("/")
    if not slash:
        remote, base_branch = "origin", base
    # Pushed means the remote has a branch of this name. The configured
    # upstream says nothing: `git worktree add -b X origin/main` tracks main.
    remote_ref = f"refs/remotes/{remote}/{branch}"
    pushed = bool(branch) and (
        git_optional(repo, "rev-parse", "--verify", "--quiet", remote_ref) is not None
    )
    commits = git(repo, "log", "--format=%h %s", f"{merge_base}..HEAD").splitlines()
    status = git(repo, "status", "--short").splitlines()
    changes = collect_changes(repo, merge_base)
    trigger = hook_trigger((repo / PRE_COMMIT_CONFIG).read_text(encoding="utf-8"))
    rules = load_rules(repo)

    label = branch or "(detached HEAD)"
    out: list[str] = [f"# PR context: {label} against {base}", ""]
    out.append(f"- Branch: {label}")
    if pushed:
        unpushed = git(repo, "rev-list", "--count", f"{remote_ref}..HEAD").strip()
        out.append(f"- Pushed: yes, as {remote}/{branch}; {unpushed} commits not yet")
    else:
        out.append(f"- Pushed: no, {remote} has no branch named {label}")
    out.append(f"- Base: {base}; branch is {ahead} ahead, {behind} behind")
    out.append(f"- Uncommitted or untracked files: {len(status)}")
    if not branch or branch == base_branch:
        out.append("- WARNING: not on a feature branch; create one before committing")
    out.append("")

    out.append("## Commits on this branch")
    out += [f"- {commit}" for commit in commits] or ["- none"]
    out.append("")

    if status:
        out.append("## Uncommitted work (git status --short)")
        out += [f"    {line}" for line in status[:MAX_STATUS_LINES]]
        if len(status) > MAX_STATUS_LINES:
            out.append(f"    ... {len(status) - MAX_STATUS_LINES} more")
        out.append("")

    out.append("## Changed files against the merge base, uncommitted work included")
    if not changes:
        out += [f"- none: nothing to open a pull request for against {base}", ""]
        return "\n".join(out)
    for change in changes:
        moved = f" (from {change.old_path})" if change.old_path else ""
        out.append(f"- {change.status} {change.path}{moved}")
    out.append("")

    out.append("## Tests")
    required = tests_required_by(changes, trigger)
    if required:
        shown = ", ".join(required[:8]) + (" ..." if len(required) > 8 else "")
        out.append(f"- REQUIRED: code or config changed: {shown}")
    else:
        out.append("- Not required: every change is Markdown outside the test trigger")
    out.append("")

    out.append("## Rules whose paths match a change")
    matched = False
    for rule in rules:
        hits = [
            path
            for change in changes
            for path in (change.path, change.old_path)
            if path and rule.matches(path)
        ]
        if hits:
            matched = True
            shown = ", ".join(sorted(set(hits))[:6])
            out.append(f"- {rule.path} <- {shown}")
    if not matched:
        out.append("- none")
    out.append("")

    uncovered = [
        change.path
        for change in changes
        if change.status in "A?"
        and change.path.startswith(RULE_COVERED_PREFIXES)
        and not any(rule.matches(change.path) for rule in rules)
    ]
    if uncovered:
        out.append("## New files no rule's paths cover")
        out += [f"- {path}" for path in uncovered]
        out.append("")

    out.append("## Docs that mention a changed path")
    mentions = mentions_by_doc(repo, changes)
    if not mentions:
        out.append("- none")
    for doc, entries in sorted(mentions.items()):
        for target, lines, stale in entries:
            shown = ", ".join(f"L{line}" for line in lines[:MAX_LINES_PER_MENTION])
            more = " ..." if len(lines) > MAX_LINES_PER_MENTION else ""
            flag = "STALE (path removed) " if stale else ""
            out.append(f"- {doc}: {flag}{target} at {shown}{more}")
    out.append("")
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument(
        "--base", default=DEFAULT_BASE, help="base ref (default: %(default)s)"
    )
    args = parser.parse_args(argv)
    try:
        root = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        print(render(Path(root), args.base))
    except ContextError as error:
        print(f"pr_context: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
