```text
GIT WORKTREE INSPECTOR █
LOCAL READ-ONLY INVENTORY [PYTHON 3.9+ / GIT]

~~~

PACKAGE:  0.1.0
SCHEMA:   1.0.0
RUNTIME:  STDLIB ONLY
MODE:     READ-ONLY / LOCAL REFS ONLY
LICENSE:  APACHE-2.0

~~~

INTERFACES:
 - CLI        git-worktree-inspector
 - PYTHON     git_worktree_inspector.inspect
 - SKILL      skills/git-worktree-inspector/SKILL.md
 - REFERENCE  docs/api.md | docs/llms.txt
```

~*~

### ABOUT

Local, read-only Git worktree inventory for agents and developer tools.
Enumerates registered worktrees, Git-visible changes and conflicts, local upstream divergence, and optional committed-tree comparisons. One stdlib-only Python implementation powers the CLI and API; a separate skill specifies how agents interpret the output.

### INSTALL

Requirements: Python 3.9+, Git supporting `worktree list --porcelain -z` and `rev-parse --path-format=absolute`. No third-party runtime dependency or hosted service. Installed from GitHub (no PyPI or npm package). Builds require `setuptools`; the offline packaging test also requires `pip`, `setuptools`, and `wheel`.

```sh
python3 -m pip install "git+https://github.com/yuanhaorannnnnn/git-worktree-inspector.git"
git-worktree-inspector --version
```

Or run directly from a source checkout without installing:

```sh
python3 -B -m git_worktree_inspector /path/to/repository
```

### USAGE

```sh
# Full versioned JSON inventory
git-worktree-inspector /path/to/repository --base main

# Compact monospace summary
git-worktree-inspector /path/to/repository --format summary

# Filter worktrees and cap ahead_commits on large unpushed repos
git-worktree-inspector /path/to/repository --only dirty --only errors --max-ahead-commits 20
```

Sample `--format summary` output:

```text
GIT WORKTREE INSPECTOR | schema 1.0.0 | complete=true | worktrees=2
root: /path/to/repository
common: /path/to/repository/.git

STATE  BRANCH   HEAD      UPSTREAM   CHANGES  PATH
clean  main     ad7e8a2d  +0/-0      0        /path/to/repository
dirty  feature  4e709cc6  local(+2)  3        /path/to/worktree
```

Python API:

```python
from git_worktree_inspector import filter_worktrees, format_summary, inspect

result = inspect('/path/to/repository', base='main', max_ahead_commits=50)
dirty = filter_worktrees(result, only=('dirty', 'conflicts'))
print(format_summary(dirty))
```

### AGENT SKILL

The distributable skill is [`skills/git-worktree-inspector/SKILL.md`](skills/git-worktree-inspector/SKILL.md). Installing the skill does not install the CLI or its Python/Git prerequisites.

```sh
npx skills add yuanhaorannnnnn/git-worktree-inspector --skill git-worktree-inspector --agent codex
```

To install from a local checkout, replace the repository slug with the local directory path, or copy the skill directory to your agent's skill path.

### REFERENCE

- [CLI and Python API reference](docs/api.md) — options, exit codes, schema 1.0.0 fields, and limits
- [Compact agent reference (`llms.txt`)](docs/llms.txt) — single-page machine summary

### BOUNDARIES

- Check exit code (`0` complete, `2` partial/unstable, `1` invalid input returning top-level `error`), `complete`, `errors`, and each worktree's `snapshot_stable` before relying on data.
- Local refs only; no `fetch`, remote verification, write, cleanup, or closeout decision.
- `git_visible_clean` excludes ignored files; `committed_trees_equal` ignores uncommitted and ignored files.
- `task_ownership` and `active_writer` are `unknown`; observations are non-atomic.
- Bare repositories are unsupported; unborn and `--orphan` worktrees report a `null` HEAD.
- Output contains local paths and filenames; treat raw output as potentially sensitive.

### TESTS

```sh
python3 -B -m unittest discover -s tests -v
```

Tests create temporary local Git repositories and do not access the network.

### LICENSE

Apache License 2.0. See [LICENSE](LICENSE). Git and Python remain separately licensed dependencies and are not bundled.
