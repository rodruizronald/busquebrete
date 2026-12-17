---
name: create-pr
description: Open a pull request for the current branch of this repository, ready to merge. Recaps every change against main, brings the docs (README, CLAUDE.md, docs/, .claude/rules/, skills) up to date with the code, runs the test suite whenever code or config changed, then commits, pushes, and opens or updates the PR with a recap, docs, and tests summary. Use whenever the user asks to open, create, raise, submit, or update a PR, to "ship this for review", or to push finished work to main, even if they don't say "skill".
allowed-tools: Bash(uv run python .claude/skills/create-pr/scripts/pr_context.py*)
---

# Create a pull request

A PR here is the only way to `main`, and it is squash-merged with its title
as the commit subject, so the PR is the record of the change. Its job is to
leave `main` coherent: code that passes the suite, and docs that describe
that code as it now is. Docs drift is the failure this skill exists to
prevent; nobody revisits them after merge.

## 1. Gather context

```bash
git fetch origin main
uv run python .claude/skills/create-pr/scripts/pr_context.py
gh pr view --json number,url,state 2>/dev/null   # an open PR means update it
```

The script is read-only. It lists commits, uncommitted and untracked work,
every changed file against the merge base, whether tests are required, the
`.claude/rules/` files whose `paths:` match a change, new files no rule
covers, and docs that mention a changed path (`STALE` when that path was
deleted or renamed).

Stop and tell the user when there is nothing to open a PR for. On `main` or a
detached HEAD, create a branch first (`git switch -c <type>/<short-slug>`,
which carries uncommitted work along); `main` refuses direct pushes.

Uncommitted work is probably part of the PR, but not certainly. Include what
belongs to the change, and ask about files that look unrelated or accidental
rather than guessing. Never stage `.env*`, `data/`, or `output/`.

## 2. Recap the change

Read the actual diff, not only the commit subjects:

```bash
git diff $(git merge-base origin/main HEAD)     # committed and uncommitted
```

Read untracked files in full. Then write the recap, grouped by area
(discovery, pipeline, eligibility, persistence, tooling, docs), one bullet per
change: what it does and why. Call out anything a reader of `main` would trip
over: a changed CLI flag or default, a schema change, a removed or renamed
file, symbol, or command, a new dependency, a changed model or prompt. That
list of user-visible changes drives step 3. Keep the recap short; the diff
holds the detail.

Then have the `invariant-reviewer` subagent review the branch (the Agent tool
with `subagent_type: invariant-reviewer`; it reads the diff itself). Fix a
confirmed violation only with the user's go-ahead, because the fix becomes
part of the PR. Keep its verdict, and each finding with how it was resolved,
for the PR body.

## 3. Bring the docs up to date

For every change in the recap, ask which doc now says something false or
leaves out something a reader needs, then read that doc and fix it. Start
from the script's leads (matched rules, mentions, stale paths, uncovered
files), but the recap decides: a renamed flag can be cited in a doc that
names no changed path.

Each doc has one altitude. Put a fact in the one doc that owns it and
nowhere else; duplicated detail is how docs drift.

| Doc | Owns | Update when |
|---|---|---|
| `.claude/rules/<area>.md` | Exact contracts for its `paths:`: flags, defaults, statuses, thresholds, invariants | A change alters anything it states. A new file outside every rule's `paths:` needs adding to the right rule |
| `CLAUDE.md` | Always-on guidance: overview, commands, console scripts, package roots, always-on rules, the rules table | A command, console script, package root, cross-cutting invariant, or rule file is added, removed, or renamed. Keep it short; detail belongs in a rule |
| `README.md` | Setup and how to run things, for a human | Setup, a documented command, or the onboarding flow changes |
| `docs/ARCHITECTURE.md` | The big picture and why: components, layering, strategy families, tables, lifecycle, invariants | The shape of the system changes. Never add flag-level or threshold detail here |
| `docs/ELIGIBILITY_FLOW.md` | Eligibility policy, model, evaluation results, known weaknesses | The eligibility prompt, model, grounding, or evaluation changes |
| `docs/CVE_MITIGATION_LOG.md` | Dependency security findings | A dependency change resolves or adds a finding |
| `.claude/skills/*/SKILL.md` and `references/` | Workflows | A command, script, or flag they use changes |

Also check:

- **Citations from code.** Docstrings and comments cite doc sections, such as
  ``docs/ARCHITECTURE.md ("Running a scan")``. When a heading changes, run
  `grep -rn "<old heading>" src scripts tests .claude` and fix the citations.
- **Everything the script flags `STALE`.** Each one points at a path that no
  longer exists.

Write docs as a description of the code as it is now. Verify each claim
against the code; don't infer it from the diff. No changelog prose ("now",
"previously", "was changed to"), because history lives in git. Implemented
code and offline tests are not evidence of live quality, so don't claim it.

If no doc needs a change, that is a finding too. Say why in the PR body.

## 4. Commit

Commit on the feature branch. Each message is one conventional-commit subject
line of 100 characters or fewer, with no body
(`feat: add X`, `fix: Y`, `docs: Z`). A PreToolUse hook rejects anything else
and says why: fix the message and retry. Pass the message with `-m`, and
never bypass hooks with `--no-verify`, `-n`, or `SKIP=`. Stage files by name.

Pre-commit runs ruff, mypy, and the full test suite on any staged code. If an
auto-fixer rewrites a file, stage it again and commit again. A test failure at
commit time means step 6 applies now.

## 5. Bring the branch up to date with main

The ruleset merges only a branch that is current with `main`. If the script
showed the branch behind `origin/main`, update it now, before testing, so the
tests run on what will merge:

- not pushed yet: `git rebase origin/main`
- already pushed: `git merge origin/main` (a rebase would need a force-push)

On conflicts, abort (`git rebase --abort` or `git merge --abort`) and ask the
user how to resolve them. Don't resolve another author's intent by guessing.

## 6. Run the tests (required when code changed)

When the script said `REQUIRED`, run the gates on the final tree:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run --group test pytest tests/
```

One run counts and needs no repeat: the step 4 commit's pre-commit output
showed `snapshot regression tests....Passed`, and nothing changed afterward
(no rebase, merge, or further edit). A docs-only change (the script says
`Not required`) runs no tests. Its commit's whitespace hooks are enough.

The snapshot tests need Chromium. If it is missing, run
`uv run playwright install chromium`. Never substitute a live agent or model
run. They need provider keys and are never a merge gate here.

If anything fails, don't push or open the PR. Report each failure with its
output and your diagnosis: caused by this change, already failing on `main`,
or environmental. Fix it only with the user's go-ahead, because the fix
becomes part of the PR.

## 7. Push and open the PR

```bash
git push -u origin HEAD
```

Title: the same conventional-commit form as a commit subject, at most
90 characters, because GitHub appends ` (#N)` and the `pr-title` check caps
the result at 100. When the branch holds one change, the title is usually its
commit subject.

```bash
gh pr create --base main --title "<type>: <subject>" --body "$(cat <<'EOF'
## Summary
- <recap bullets from step 2>

## Invariant review
- <the invariant-reviewer verdict, and each finding with how it was resolved>

## Documentation
- <each doc updated and what changed, or: No update needed: <why>>

## Tests
- <each gate and its result, e.g. `pytest tests/`: 812 passed>
- <or: Docs-only change; no tests required>
EOF
)"
```

End the body with the attribution line your session requires, if any. If
`gh pr view` found an open PR for this branch, the push already updated it.
Refresh its body with `gh pr edit --body ...` instead of creating a second
one.

## 8. Report

Reply briefly: the PR URL, the recap in a few bullets, the docs you updated,
and the test result. CI runs on its own; mention its status only if you
checked it. Never merge the PR. That is the user's call.
