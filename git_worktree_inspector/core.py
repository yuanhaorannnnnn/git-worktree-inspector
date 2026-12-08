"""Read-only Git worktree observation, independent of repository policy."""
from __future__ import annotations

import datetime as dt
import math
import os
from pathlib import Path
import subprocess
from typing import Any, Iterable

SCHEMA_VERSION = '1.0.0'
VALID_FILTERS = ('dirty', 'conflicts', 'errors', 'unstable')
_STRIP_GIT_ENV = (
    'GIT_DIR',
    'GIT_WORK_TREE',
    'GIT_COMMON_DIR',
    'GIT_INDEX_FILE',
    'GIT_OBJECT_DIRECTORY',
    'GIT_ALTERNATE_OBJECT_DIRECTORIES',
    'GIT_NAMESPACE',
    'GIT_PREFIX',
)


class GitError(Exception):
    pass


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_GIT_ENV}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_PAGER='cat')
    return env


def git(repo: str, *args: str, timeout: float = 30) -> bytes:
    command = ['git', '--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', repo, *args]
    try:
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=_git_env(), timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f'git execution failed: {exc}') from exc
    if p.returncode:
        detail = p.stderr.decode('utf-8', 'replace').strip()
        raise GitError(f'git {args[0]} failed ({p.returncode}): {detail}')
    return p.stdout


def _git_config_get(repo: str, key: str, timeout: float) -> str | None:
    command = ['git', '--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', repo, 'config', '--get', key]
    try:
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=_git_env(), timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f'git config failed: {exc}') from exc
    if p.returncode == 1:
        return None
    if p.returncode != 0:
        detail = p.stderr.decode('utf-8', 'replace').strip()
        raise GitError(f'unable to read upstream configuration ({p.returncode}): {detail}')
    return decode(p.stdout.rstrip(b'\r\n')).strip() or None


def decode(data: bytes) -> str:
    return os.fsdecode(data)


def resolve_commit(repo: str, ref: str, timeout: float) -> str:
    return git(repo, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}', timeout=timeout).decode('ascii').strip()


def common_dir(repo: str, timeout: float) -> str:
    result = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir', timeout=timeout)
    return str(Path(decode(result.rstrip(b'\r\n'))).resolve())


def list_worktrees(repo: str, timeout: float) -> list[dict[str, Any]]:
    data = git(repo, 'worktree', 'list', '--porcelain', '-z', timeout=timeout)
    rows: list[dict[str, Any]] = []
    row: dict[str, Any] = {}
    for item in data.split(b'\0'):
        if not item:
            if row:
                rows.append(row)
                row = {}
            continue
        key, sep, value = item.partition(b' ')
        row[key.decode('ascii')] = decode(value) if sep else True
    if row:
        rows.append(row)
    return rows


def read_status(repo: str, timeout: float) -> list[dict[str, str]]:
    parts = git(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all', timeout=timeout).split(b'\0')
    entries = []
    i = 0
    while i < len(parts) and parts[i]:
        record = parts[i]
        i += 1
        if len(record) < 4 or record[2:3] != b' ':
            raise GitError('malformed git status record')
        code = record[:2].decode('ascii')
        entry = {'status': code, 'path': decode(record[3:])}
        if 'R' in code or 'C' in code:
            if i >= len(parts) or not parts[i]:
                raise GitError('incomplete rename/copy status record')
            entry['original_path'] = decode(parts[i])
            i += 1
        entries.append(entry)
    return entries


def branch_upstream(repo: str, branch: str | None, timeout: float) -> dict[str, Any]:
    if not branch:
        return {'state': 'detached', 'ref': None, 'commit': None, 'ahead': None, 'behind': None}
    full = decode(git(repo, 'for-each-ref', '--format=%(upstream)', branch, timeout=timeout).rstrip(b'\r\n')).strip()
    if not full:
        # Resolve configuration separately: a configured but missing ref must not look unconfigured.
        short = branch.removeprefix('refs/heads/')
        # rev-parse distinguishes an unset upstream from a configured but missing upstream.
        try:
            full = decode(git(repo, 'rev-parse', '--symbolic-full-name', '@{upstream}', timeout=timeout).rstrip(b'\r\n')).strip()
        except GitError:
            # An upstream requires both branch.<name>.remote and branch.<name>.merge in Git.
            remote = _git_config_get(repo, f'branch.{short}.remote', timeout)
            merge = _git_config_get(repo, f'branch.{short}.merge', timeout)
            if remote and merge:
                return {'state': 'configured_unresolved', 'ref': None, 'commit': None, 'ahead': None, 'behind': None}
            return {'state': 'not_configured', 'ref': None, 'commit': None, 'ahead': None, 'behind': None}
    commit = resolve_commit(repo, full, timeout)
    return {'state': 'configured', 'ref': full, 'commit': commit, 'ahead': None, 'behind': None}


def comparison(repo: str, base_sha: str, head: str, timeout: float) -> dict[str, Any]:
    counts = git(repo, 'rev-list', '--left-right', '--count', base_sha + '...' + head, timeout=timeout).decode('ascii').split()
    base_tree = git(repo, 'rev-parse', base_sha + '^{tree}', timeout=timeout).decode('ascii').strip()
    head_tree = git(repo, 'rev-parse', head + '^{tree}', timeout=timeout).decode('ascii').strip()
    return {'base_commit': base_sha, 'head_commit': head, 'base_only_commits': int(counts[0]),
            'head_only_commits': int(counts[1]), 'base_tree': base_tree, 'head_tree': head_tree,
            'committed_trees_equal': base_tree == head_tree, 'includes_working_changes': False}


def inspect(repo: str, *, base: str | None = None, timeout: float = 30,
            max_ahead_commits: int | None = None) -> dict[str, Any]:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be a finite positive number')
    if max_ahead_commits is not None:
        if isinstance(max_ahead_commits, bool) or not isinstance(max_ahead_commits, int) or max_ahead_commits < 0:
            raise ValueError('max_ahead_commits must be a non-negative integer')
    repo_path = str(Path(repo).resolve())
    root = decode(git(repo_path, 'rev-parse', '--show-toplevel', timeout=timeout).rstrip(b'\r\n'))
    root = str(Path(root).resolve())
    shared = common_dir(root, timeout)
    base_sha = resolve_commit(root, base, timeout) if base is not None else None
    listed = list_worktrees(root, timeout)
    rows, errors = [], []
    for item in listed:
        path = item.get('worktree')
        row: dict[str, Any] = {'path': path, 'branch': item.get('branch'), 'head': item.get('HEAD'),
            'detached': bool(item.get('detached')), 'bare': bool(item.get('bare')),
            'locked': item.get('locked', False), 'prunable': item.get('prunable', False),
            'git_status': None, 'git_visible_clean': None,
            'has_conflicts': None, 'upstream': None, 'comparison': None, 'snapshot_stable': False,
            'active_writer': 'unknown', 'task_ownership': 'unknown', 'ignored_files': 'not_inspected'}
        try:
            if not isinstance(path, str):
                raise GitError('worktree record has no path')
            if common_dir(path, timeout) != shared:
                raise GitError('worktree Git common directory mismatch')
            if item.get('bare'):
                raise GitError('bare worktree entry is unsupported')
            enumerated_head = item.get('HEAD')
            unborn = isinstance(enumerated_head, str) and bool(enumerated_head) and not enumerated_head.strip('0')
            if unborn:
                row['head'] = None
                sym = decode(git(path, 'symbolic-ref', '-q', 'HEAD', timeout=timeout).rstrip(b'\r\n'))
                if git(path, 'for-each-ref', '--format=%(refname)', sym, timeout=timeout).strip():
                    raise GitError('HEAD changed after worktree enumeration')
                head = None
            else:
                head = resolve_commit(path, 'HEAD', timeout)
            if not unborn and head != enumerated_head:
                raise GitError('HEAD changed after worktree enumeration')
            before = read_status(path, timeout)
            upstream = ({'state': 'unborn', 'ref': None, 'commit': None, 'ahead': None, 'behind': None}
                        if unborn else branch_upstream(path, item.get('branch'), timeout))
            if upstream['state'] == 'configured_unresolved':
                raise GitError('configured upstream could not be resolved')
            if upstream['state'] == 'configured' and head is not None:
                counts = git(path, 'rev-list', '--left-right', '--count', upstream['commit'] + '...' + head, timeout=timeout).decode('ascii').split()
                upstream['behind'], upstream['ahead'] = int(counts[0]), int(counts[1])
                if max_ahead_commits == 0:
                    upstream['ahead_commits'] = []
                elif max_ahead_commits is not None:
                    upstream['ahead_commits'] = git(path, 'rev-list', f'--max-count={max_ahead_commits}',
                                                    upstream['commit'] + '..' + head, timeout=timeout).decode('ascii').splitlines()
                else:
                    upstream['ahead_commits'] = git(path, 'rev-list', upstream['commit'] + '..' + head, timeout=timeout).decode('ascii').splitlines()
                upstream['ahead_commits_truncated'] = upstream['ahead'] > len(upstream['ahead_commits'])
            elif head is not None:
                # A local-only result cannot establish remote publication.
                if max_ahead_commits is None:
                    commits = git(path, 'rev-list', head, '--not', '--remotes', timeout=timeout).decode('ascii').splitlines()
                    total_unpushed = len(commits)
                else:
                    total_unpushed = int(git(path, 'rev-list', '--count', head, '--not', '--remotes', timeout=timeout).decode('ascii').strip())
                    commits = ([] if max_ahead_commits == 0 else
                               git(path, 'rev-list', f'--max-count={max_ahead_commits}',
                                   head, '--not', '--remotes', timeout=timeout).decode('ascii').splitlines())
                upstream['commits_not_in_local_remote_refs'] = total_unpushed
                upstream['ahead_commits'] = commits
                upstream['ahead_commits_truncated'] = total_unpushed > len(commits)
            else:
                upstream['ahead_commits'] = []
                upstream['ahead_commits_truncated'] = False
            cmp = comparison(root, base_sha, head, timeout) if base_sha and head else None
            after = read_status(path, timeout)
            if unborn:
                current_items = list_worktrees(root, timeout)
                end_entry = next((v for v in current_items if v.get('worktree') == path), None)
                end_head_raw = end_entry.get('HEAD') if end_entry else None
                end_head = None if isinstance(end_head_raw, str) and end_head_raw and not end_head_raw.strip('0') else 'changed'
            else:
                end_head = resolve_commit(path, 'HEAD', timeout)
            stable = before == after and head == end_head
            conflicts = any(e['status'] in ('DD', 'AU', 'UD', 'UA', 'DU', 'AA', 'UU') for e in before)
            row.update(head=head, git_status=before, git_visible_clean=not before, has_conflicts=conflicts,
                       upstream=upstream, comparison=cmp, snapshot_stable=stable)
            if not stable:
                errors.append({'path': path, 'error': 'HEAD or Git-visible status changed during observation'})
        except (GitError, ValueError, UnicodeError, subprocess.TimeoutExpired) as exc:
            row['error'] = str(exc)
            errors.append({'path': path, 'error': str(exc)})
        rows.append(row)
    return {'schema_version': SCHEMA_VERSION, 'observed_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
            'repository': {'root': root, 'git_common_dir': shared},
            'base': {'requested': base, 'commit': base_sha} if base is not None else None,
            'worktrees': rows, 'errors': errors, 'complete': not errors,
            'limitations': ['Local refs only; no fetch or remote verification.',
                'Ignored files, active writers, ownership, and safe-to-remove state are not determined.',
                'Observations are non-atomic; unchanged status does not prove file contents or upstream did not change.']}


def _matches_filter(row: dict[str, Any], name: str) -> bool:
    if name == 'dirty':
        return row.get('git_visible_clean') is False
    if name == 'conflicts':
        return row.get('has_conflicts') is True
    if name == 'errors':
        return bool(row.get('error'))
    if name == 'unstable':
        return row.get('snapshot_stable') is False
    raise ValueError(f'unknown filter: {name}')


def filter_worktrees(result: dict[str, Any], *, only: Iterable[str] = ()) -> dict[str, Any]:
    selected: list[str] = []
    for name in only:
        if name not in VALID_FILTERS:
            raise ValueError(f'unknown filter: {name}')
        if name not in selected:
            selected.append(name)
    if not selected:
        return result
    all_rows = result['worktrees']
    matched = [row for row in all_rows if any(_matches_filter(row, name) for name in selected)]
    filtered = dict(result)
    filtered['worktrees'] = matched
    filtered['filter'] = {
        'only': selected,
        'matched_worktrees': len(matched),
        'total_worktrees': len(all_rows),
    }
    return filtered


def _row_state(row: dict[str, Any]) -> str:
    if row.get('error'):
        return 'error'
    if not row.get('snapshot_stable'):
        return 'unstable'
    if row.get('has_conflicts'):
        return 'conflict'
    if row.get('git_visible_clean') is False:
        return 'dirty'
    return 'clean'


def _row_branch(row: dict[str, Any]) -> str:
    if row.get('bare'):
        return '(bare)'
    branch = row.get('branch')
    if isinstance(branch, str) and branch:
        return branch.removeprefix('refs/heads/')
    if row.get('detached'):
        return '(detached)'
    return '(unborn)'


def _row_upstream(row: dict[str, Any]) -> str:
    upstream = row.get('upstream')
    if not isinstance(upstream, dict):
        return '-'
    state = upstream.get('state')
    mark = '*' if upstream.get('ahead_commits_truncated') else ''
    if state == 'configured':
        return f"+{upstream.get('ahead')}/-{upstream.get('behind')}{mark}"
    if state == 'not_configured':
        return f"local(+{upstream.get('commits_not_in_local_remote_refs')}){mark}"
    if state == 'detached':
        return f"detached(+{upstream.get('commits_not_in_local_remote_refs')}){mark}"
    if state == 'unborn':
        return 'unborn'
    return str(state or '-')


def format_summary(result: dict[str, Any]) -> str:
    repo = result.get('repository', {})
    worktrees = result.get('worktrees', [])
    flt = result.get('filter')
    count_label = (f"{flt['matched_worktrees']}/{flt['total_worktrees']}"
                   if isinstance(flt, dict) else str(len(worktrees)))
    lines = [
        f"GIT WORKTREE INSPECTOR | schema {result.get('schema_version')} | complete={str(bool(result.get('complete'))).lower()} | worktrees={count_label}",
        f"root: {repo.get('root')}",
        f"common: {repo.get('git_common_dir')}",
    ]
    base = result.get('base')
    if isinstance(base, dict):
        lines.append(f"base: {base.get('requested')} ({str(base.get('commit', ''))[:8]})")
    if isinstance(flt, dict):
        lines.append(f"filter: {','.join(flt.get('only', []))}")
    lines.append('')
    table = [('STATE', 'BRANCH', 'HEAD', 'UPSTREAM', 'CHANGES', 'PATH')]
    for row in worktrees:
        head = row.get('head')
        head_short = head[:8] if isinstance(head, str) and head else ('unborn' if row.get('upstream', {}) and row.get('upstream', {}).get('state') == 'unborn' else '-')
        status = row.get('git_status')
        changes = str(len(status)) if isinstance(status, list) else '-'
        table.append((_row_state(row), _row_branch(row), head_short, _row_upstream(row), changes, str(row.get('path') or '-')))
    widths = [max(len(r[i]) for r in table) for i in range(5)]
    for r in table:
        prefix = '  '.join(r[i].ljust(widths[i]) for i in range(5))
        lines.append(f'{prefix}  {r[5]}')
    errors = result.get('errors') or []
    if errors:
        lines.append('')
        lines.append('ERRORS:')
        for err in errors:
            lines.append(f"  - {err.get('path')}: {err.get('error')}")
    return '\n'.join(lines)
