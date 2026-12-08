# CLI and Python API — package 0.1.0 / JSON schema 1.0.0

## CLI

```
git-worktree-inspector --version
git-worktree-inspector --help
git-worktree-inspector REPOSITORY [--base REF] [--timeout SECONDS]
```

`REPOSITORY` may be a worktree path or a directory inside one. `--base` is an optional locally resolvable commit or ref used for committed-tree comparison; it has no default. `--timeout` is the timeout for **each** Git command, in seconds, and defaults to 30. This is not a whole-run time limit.

On success or an operational error, stdout is JSON. Exit `0`: complete; `2`: one or more worktrees failed or changed during observation; `1`: invalid repository, base or configuration. Exit `1` returns `{"schema_version": "...", "complete": false, "error": "..."}` (singular `error`, without `worktrees` or `errors`); exits `0` and `2` return the full observation object with `worktrees` and `errors`. CLI argument parsing errors are reported by argparse on stderr. A consumer must check process status, `complete`, and `errors` (or `error` on exit `1`), including per-worktree errors; process success does not prove the repo has no dirty files.

## Python

```python
from git_worktree_inspector import GitError, SCHEMA_VERSION, __version__, inspect

try:
    result = inspect('/path/to/repository', base='main', timeout=30)
except (GitError, ValueError) as exc:
    print(f'Unable to inspect: {exc}')
else:
    if not result['complete']:
        print('Partial observation:', result['errors'])
    for worktree in result['worktrees']:
        print(worktree['path'], worktree['git_visible_clean'])
```

A returned dictionary is equivalent to the CLI JSON (the CLI additionally replaces lone surrogates from non-UTF-8 OS paths with U+FFFD so stdout stays valid RFC 8259 JSON). Invalid root, missing Git or invalid base raises `GitError`; non-finite, boolean, non-numeric or non-positive `timeout` raises `ValueError`. Individual worktree failures are returned in `errors`, not raised as a whole-repository error. `SCHEMA_VERSION` describes output shape, independent of the package version `__version__`.

## Interpretation

- Top-level keys (exit `0`/`2` and `inspect()`): `schema_version`, `observed_at_utc`, `repository` (`root`, `git_common_dir`), `base` (`null` or `{requested, commit}`), `worktrees`, `errors` (`[{path, error}]`), `complete`, and `limitations`.
- `repository.root`, `git_common_dir`: observed local repository identity. Each worktree's common directory is checked against it.
- `worktrees[]`: `path`, `branch` (`refs/heads/...` or `null`), `head` (commit SHA or `null` for unborn), `detached` (`bool`), `bare` (`bool`), `locked` (`false`, `true`, or lock reason `str`), `prunable` (`false`, `true`, or prune reason `str`), `git_status`, `git_visible_clean`, `has_conflicts`, `upstream`, `comparison`, `snapshot_stable`, `active_writer`, `task_ownership`, `ignored_files`, and optional `error` when inspecting that worktree failed.
- `worktrees[].git_status`: Git porcelain XY codes (`status`, `path`, and `original_path` for renames/copies). `git_visible_clean` excludes ignored files; `has_conflicts` covers unmerged index entries only.
- `upstream`: `state` is `configured`, `not_configured`, `detached`, or `unborn`. Requires both `branch.<name>.remote` and `branch.<name>.merge` to be treated as configured; an unresolvable configured upstream returns a worktree error. Configured upstreams report `ref`, `commit`, `ahead`, `behind`, and `ahead_commits`; detached/no-upstream worktrees report `commits_not_in_local_remote_refs` and `ahead_commits` (all commits reachable from `HEAD` not in local `refs/remotes/*`); unborn worktrees report `ahead_commits: []`. These are not live remote checks.
- `comparison`: optional `{base_commit, head_commit, base_only_commits, head_only_commits, base_tree, head_tree, committed_trees_equal, includes_working_changes}` (`includes_working_changes` is always `false`). For an unborn HEAD or omitted `--base` it is `null`.
- `task_ownership` and `active_writer` are `unknown`; ignored files are `not_inspected`. `snapshot_stable` checks HEAD and Git status twice but is not an atomic file snapshot or proof of writer inactivity.

## Boundaries

No fetch, remote verification, worktree modification, cleanup, submission, ownership inference, or closeout decision is performed. Bare repositories are unsupported (passing a bare repo exits `1`; when inspecting a linked worktree attached to a bare main repo, the bare entry itself is reported as a per-worktree error while linked worktrees are still inspected). Unborn/orphan worktrees report `head: null`, `upstream.state: "unborn"`, and `comparison: null`. Output contains local paths and filenames; treat it as potentially sensitive. Git failures, timeout, unavailable worktrees, inconsistent state and partial results are not evidence that a worktree is clean.
