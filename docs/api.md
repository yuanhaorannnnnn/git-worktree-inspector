# CLI and Python API — package 0.1.0 / JSON schema 1.0.0

## Quick start

Requires Python 3.9+ and Git with `worktree list --porcelain -z` and `rev-parse --path-format=absolute` support. The CLI uses the Python standard library. Install from GitHub:

```sh
python3 -m pip install 'git+https://github.com/yuanhaorannnnnn/git-worktree-inspector.git'
git-worktree-inspector /path/to/repository --format summary
```

From a source checkout, run `python3 -B -m git_worktree_inspector /path/to/repository` without installing. Use `--base main` to compare against a local ref, or `--only dirty --only errors --max-ahead-commits 20` to focus on dirty or failed worktrees and limit the reported ahead commit IDs.

## CLI

```
git-worktree-inspector --version
git-worktree-inspector --help
git-worktree-inspector REPOSITORY [--base REF] [--timeout SECONDS]
                                  [--max-ahead-commits N]
                                  [--only {dirty,conflicts,errors,unstable}]...
                                  [--format {json,summary}]
```

`REPOSITORY` may be a worktree path or a directory inside one. `--base` is an optional locally resolvable commit or ref used for committed-tree comparison; it has no default. `--timeout` is the timeout for **each** Git command, in seconds, and defaults to 30. This is not a whole-run time limit. `--max-ahead-commits N` caps `upstream.ahead_commits` per worktree (`0` omits commit SHAs while keeping exact counts and setting `ahead_commits_truncated`). `--only` filters the displayed `worktrees` list (repeatable, OR-combined) while keeping `complete`, `errors`, and exit codes faithful to the full repository. `--format summary` prints a compact monospace table instead of JSON (errors on exit `1` go to stderr in summary mode).

On success or an operational error in default JSON mode, stdout is JSON. Exit `0`: complete; `2`: one or more worktrees failed or changed during observation; `1`: invalid repository, base or configuration. Exit `1` returns `{"schema_version": "...", "complete": false, "error": "..."}` (singular `error`, without `worktrees` or `errors`); exits `0` and `2` return the full observation object with `worktrees` and `errors`. CLI argument parsing errors are reported by argparse on stderr. A consumer must check process status, `complete`, and `errors` (or `error` on exit `1`), including per-worktree errors; process success does not prove the repo has no dirty files.

## Python

```python
from git_worktree_inspector import (
    GitError, SCHEMA_VERSION, VALID_FILTERS, __version__,
    filter_worktrees, format_summary, inspect,
)

try:
    result = inspect('/path/to/repository', base='main', timeout=30, max_ahead_commits=50)
except (GitError, ValueError) as exc:
    print(f'Unable to inspect: {exc}')
else:
    if not result['complete']:
        print('Partial observation:', result['errors'])
    dirty = filter_worktrees(result, only=('dirty', 'conflicts'))
    print(format_summary(dirty))
```

A returned dictionary is equivalent to the CLI JSON (the CLI additionally replaces lone surrogates from non-UTF-8 OS paths with U+FFFD so stdout stays valid RFC 8259 JSON). Invalid root, missing Git or invalid base raises `GitError`; invalid `timeout`, negative/non-int `max_ahead_commits`, or unknown filter raises `ValueError`. Individual worktree failures are returned in `errors`, not raised as a whole-repository error. `SCHEMA_VERSION` describes output shape, independent of the package version `__version__`.

## Agent skill

Install the [agent skill](../skills/git-worktree-inspector/SKILL.md) for Codex:

```sh
npx skills add yuanhaorannnnnn/git-worktree-inspector --skill git-worktree-inspector --agent codex
```

From a local checkout, replace the repository slug with the checkout path or copy the skill directory to the agent's skill path. Install the CLI and its Python and Git prerequisites separately.

## Interpretation

- Top-level keys (exit `0`/`2` and `inspect()`): `schema_version`, `observed_at_utc`, `repository` (`root`, `git_common_dir`), `base` (`null` or `{requested, commit}`), `worktrees`, `errors` (`[{path, error}]`), `complete`, `limitations`, and optional `filter` (`{only, matched_worktrees, total_worktrees}`) when filtered.
- `repository.root`, `git_common_dir`: observed local repository identity. Each worktree's common directory is checked against it.
- `worktrees[]`: `path`, `branch` (`refs/heads/...` or `null`), `head` (commit SHA or `null` for unborn), `detached` (`bool`), `bare` (`bool`), `locked` (`false`, `true`, or lock reason `str`), `prunable` (`false`, `true`, or prune reason `str`), `git_status`, `git_visible_clean`, `has_conflicts`, `upstream`, `comparison`, `snapshot_stable`, `active_writer`, `task_ownership`, `ignored_files`, and optional `error` when inspecting that worktree failed.
- `worktrees[].git_status`: Git porcelain XY codes (`status`, `path`, and `original_path` for renames/copies). `git_visible_clean` excludes ignored files; `has_conflicts` covers unmerged index entries only.
- `upstream`: `state` is `configured`, `not_configured`, `detached`, or `unborn`. Requires both `branch.<name>.remote` and `branch.<name>.merge` to be treated as configured; an unresolvable configured upstream returns a worktree error. Configured upstreams report `ref`, `commit`, `ahead`, `behind`, `ahead_commits`, and `ahead_commits_truncated`; detached/no-upstream worktrees report `commits_not_in_local_remote_refs`, `ahead_commits` (commits reachable from `HEAD` not in local `refs/remotes/*`, capped when `--max-ahead-commits` is set), and `ahead_commits_truncated`; unborn worktrees report `ahead_commits: []` and `ahead_commits_truncated: false`. These are not live remote checks.
- `comparison`: optional `{base_commit, head_commit, base_only_commits, head_only_commits, base_tree, head_tree, committed_trees_equal, includes_working_changes}` (`includes_working_changes` is always `false`). For an unborn HEAD or omitted `--base` it is `null`.
- `task_ownership` and `active_writer` are `unknown`; ignored files are `not_inspected`. `snapshot_stable` checks HEAD and Git status twice but is not an atomic file snapshot or proof of writer inactivity.

## Boundaries

No fetch, remote verification, worktree modification, cleanup, submission, ownership inference, or closeout decision is performed. Bare repositories are unsupported (passing a bare repo exits `1`; when inspecting a linked worktree attached to a bare main repo, the bare entry itself is reported as a per-worktree error while linked worktrees are still inspected). Unborn/orphan worktrees report `head: null`, `upstream.state: "unborn"`, and `comparison: null`. Output contains local paths and filenames; treat it as potentially sensitive. Git failures, timeout, unavailable worktrees, inconsistent state and partial results are not evidence that a worktree is clean.
