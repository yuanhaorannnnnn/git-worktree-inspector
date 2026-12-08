import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from git_worktree_inspector import filter_worktrees, format_summary, inspect
import git_worktree_inspector.core as core


def git(repo, *args, check=True):
    return subprocess.run(['git', '-C', str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_root = Path(self.tmp.name).resolve()
        self.repo = tmp_root / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-b', 'main')
        git(self.repo, 'config', 'user.name', 'Test')
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        (self.repo / 'file.txt').write_text('base\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-m', 'base')
        self.worktree = tmp_root / 'work tree'
        git(self.repo, 'worktree', 'add', '-b', 'feature', str(self.worktree))

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self, **kwargs):
        result = inspect(str(self.repo), **kwargs)
        return result, {r['path']: r for r in result['worktrees']}

    def test_dirty_same_tree_different_history_and_upstream_absent(self):
        git(self.worktree, 'commit', '--allow-empty', '-m', 'empty')
        (self.worktree / 'file.txt').write_text('changed\n')
        (self.worktree / 'new file').write_text('new')
        result, rows = self.rows(base='main')
        self.assertTrue(result['complete'])
        row = rows[str(self.worktree)]
        self.assertFalse(row['git_visible_clean'])
        self.assertEqual({e['path'] for e in row['git_status']}, {'file.txt', 'new file'})
        self.assertTrue(row['comparison']['committed_trees_equal'])
        self.assertFalse(row['comparison']['includes_working_changes'])
        self.assertEqual(row['comparison']['head_only_commits'], 1)
        self.assertEqual(row['upstream']['state'], 'not_configured')
        self.assertEqual(row['task_ownership'], 'unknown')

    def test_upstream_pinned_ahead_behind(self):
        base = git(self.repo, 'rev-parse', 'HEAD').stdout.decode().strip()
        git(self.repo, 'remote', 'add', 'origin', 'https://example.invalid/example.git')
        git(self.repo, 'update-ref', 'refs/remotes/origin/main', base)
        git(self.repo, 'config', 'branch.feature.remote', 'origin')
        git(self.repo, 'config', 'branch.feature.merge', 'refs/heads/main')
        git(self.worktree, 'commit', '--allow-empty', '-m', 'ahead')
        result, rows = self.rows()
        self.assertTrue(result['complete'])
        upstream = rows[str(self.worktree)]['upstream']
        self.assertEqual((upstream['state'], upstream['ahead'], upstream['behind']), ('configured', 1, 0))
        self.assertEqual(upstream['commit'], base)

    def test_missing_configured_upstream_is_partial(self):
        git(self.repo, 'config', 'branch.feature.remote', 'origin')
        git(self.repo, 'config', 'branch.feature.merge', 'refs/heads/missing')
        result, rows = self.rows()
        self.assertFalse(result['complete'])
        self.assertIn('upstream', rows[str(self.worktree)]['error'])
        self.assertIsNone(rows[str(self.worktree)]['git_visible_clean'])

    def test_detached_and_different_tree(self):
        (self.worktree / 'other').write_text('other')
        git(self.worktree, 'add', '.')
        git(self.worktree, 'commit', '-m', 'other')
        git(self.worktree, 'checkout', '--detach')
        result, rows = self.rows(base='main')
        row = rows[str(self.worktree)]
        self.assertTrue(result['complete'])
        self.assertTrue(row['detached'])
        self.assertFalse(row['comparison']['committed_trees_equal'])
        self.assertEqual(row['upstream']['state'], 'detached')

    def test_rename_original_and_conflict(self):
        git(self.worktree, 'mv', 'file.txt', 'renamed file')
        _, rows = self.rows()
        entry = rows[str(self.worktree)]['git_status'][0]
        self.assertEqual((entry['path'], entry['original_path']), ('renamed file', 'file.txt'))
        git(self.worktree, 'reset', '--hard', 'HEAD')
        (self.worktree / 'file.txt').write_text('feature\n')
        git(self.worktree, 'commit', '-am', 'feature')
        (self.repo / 'file.txt').write_text('main\n')
        git(self.repo, 'commit', '-am', 'main')
        self.assertNotEqual(git(self.worktree, 'merge', 'main', check=False).returncode, 0)
        _, rows = self.rows()
        self.assertTrue(rows[str(self.worktree)]['has_conflicts'])
        self.assertEqual(rows[str(self.worktree)]['git_status'][0]['status'], 'UU')

    def test_unavailable_worktree_partial(self):
        import shutil
        shutil.rmtree(self.worktree)
        result, rows = self.rows()
        self.assertFalse(result['complete'])
        self.assertIsNone(rows[str(self.worktree)]['git_status'])
        self.assertIn('error', rows[str(self.worktree)])

    def test_change_during_observation_partial(self):
        original = core.read_status
        calls = 0
        def changed(path, timeout):
            nonlocal calls
            calls += 1
            value = original(path, timeout)
            if calls == 2:
                return value + [{'status': '??', 'path': 'appeared'}]
            return value
        with patch.object(core, 'read_status', changed):
            result, rows = self.rows()
        self.assertFalse(result['complete'])
        self.assertFalse(rows[str(self.repo)]['snapshot_stable'])

    def test_cli_error_json_no_personal_dependencies(self):
        proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector', str(self.repo), '--base', 'nonexistent'], cwd=ROOT, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        result = json.loads(proc.stdout)
        self.assertFalse(result['complete'])
        self.assertIn('error', result)

    def test_cli_version_available_without_repository(self):
        from git_worktree_inspector import __version__
        proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector', '--version'],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.strip().endswith(__version__))

    def test_ignores_inherited_git_env_vars(self):
        other = self.repo.parent / 'other'
        other.mkdir()
        git(other, 'init', '-b', 'other-main')
        git(other, 'config', 'user.name', 'Test')
        git(other, 'config', 'user.email', 'test@example.invalid')
        (other / 'o.txt').write_text('other\n')
        git(other, 'add', '.')
        git(other, 'commit', '-m', 'other')
        polluted = {
            'GIT_DIR': str(other / '.git'),
            'GIT_WORK_TREE': str(other),
            'GIT_INDEX_FILE': str(other / '.git' / 'index'),
        }
        with patch.dict(os.environ, polluted, clear=False):
            result, rows = self.rows()
        self.assertTrue(result['complete'])
        self.assertEqual(result['repository']['root'], str(self.repo))
        self.assertIn(str(self.worktree), rows)

    def test_bare_backed_linked_worktree_reports_bare_unsupported(self):
        bare = self.repo.parent / 'bare.git'
        git(self.repo.parent, 'clone', '--bare', str(self.repo), str(bare))
        linked = self.repo.parent / 'linked-from-bare'
        git(bare, 'worktree', 'add', '-b', 'wt1', str(linked))
        result = inspect(str(linked))
        rows = {r['path']: r for r in result['worktrees']}
        self.assertFalse(result['complete'])
        self.assertTrue(rows[str(bare)]['bare'])
        self.assertIn('bare', rows[str(bare)]['error'])
        self.assertNotIn('HEAD changed', rows[str(bare)]['error'])
        self.assertFalse(rows[str(linked)]['bare'])
        self.assertTrue(rows[str(linked)]['snapshot_stable'])
        self.assertTrue(rows[str(linked)]['git_visible_clean'])

    def test_timeout_validation_rejects_non_finite_and_bool(self):
        for bad in (0, -1, float('nan'), float('inf'), float('-inf'), True):
            with self.assertRaises(ValueError):
                inspect(str(self.repo), timeout=bad)
        for flag in ('inf', 'nan', '0'):
            proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector',
                                   str(self.repo), '--timeout', flag],
                                  cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, '')
            payload = json.loads(proc.stdout)
            self.assertFalse(payload['complete'])
            self.assertIn('error', payload)

    def test_orphan_worktree_and_unborn_with_remotes(self):
        git(self.worktree, 'checkout', '--orphan', 'orphan-branch')
        git(self.worktree, 'rm', '-rf', '--quiet', '.')
        result, rows = self.rows(base='main')
        self.assertTrue(result['complete'], result['errors'])
        row = rows[str(self.worktree)]
        self.assertIsNone(row['head'])
        self.assertEqual(row['upstream']['state'], 'unborn')
        self.assertIsNone(row['comparison'])
        self.assertTrue(row['snapshot_stable'])

        unborn_repo = self.repo.parent / 'unborn-with-remote'
        unborn_repo.mkdir()
        git(unborn_repo, 'init', '-b', 'main')
        git(unborn_repo, 'remote', 'add', 'origin', str(self.repo))
        git(unborn_repo, 'fetch', 'origin')
        unborn_res = inspect(str(unborn_repo))
        self.assertTrue(unborn_res['complete'], unborn_res['errors'])
        self.assertIsNone(unborn_res['worktrees'][0]['head'])
        self.assertEqual(unborn_res['worktrees'][0]['upstream']['state'], 'unborn')

    def test_branch_remote_only_without_merge_is_not_configured(self):
        git(self.repo, 'config', 'branch.feature.remote', 'origin')
        result, rows = self.rows()
        self.assertTrue(result['complete'], result['errors'])
        self.assertEqual(rows[str(self.worktree)]['upstream']['state'], 'not_configured')

    def test_locked_without_and_with_reason(self):
        git(self.repo, 'worktree', 'lock', str(self.worktree))
        _, rows = self.rows()
        self.assertIs(rows[str(self.worktree)]['locked'], True)
        git(self.repo, 'worktree', 'unlock', str(self.worktree))
        git(self.repo, 'worktree', 'lock', '--reason', 'on removable drive', str(self.worktree))
        _, rows = self.rows()
        self.assertEqual(rows[str(self.worktree)]['locked'], 'on removable drive')

    def test_cli_sanitizes_non_utf8_surrogates(self):
        raw_path = os.fsencode(str(self.worktree)) + b'/bad_\xff_name.txt'
        try:
            with open(raw_path, 'wb') as handle:
                handle.write(b'data')
        except OSError:
            self.skipTest('filesystem does not allow non-UTF-8 filenames')
        proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector', str(self.repo)],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn('\\udcff', proc.stdout.lower())
        payload = json.loads(proc.stdout)
        self.assertTrue(payload['complete'])

    def test_max_ahead_commits_caps_shas_and_preserves_counts(self):
        for idx in range(3):
            git(self.worktree, 'commit', '--allow-empty', '-m', f'c{idx}')
        res_full = inspect(str(self.repo))
        wt_full = {r['path']: r for r in res_full['worktrees']}[str(self.worktree)]
        self.assertEqual(wt_full['upstream']['commits_not_in_local_remote_refs'], 4)
        self.assertEqual(len(wt_full['upstream']['ahead_commits']), 4)
        self.assertFalse(wt_full['upstream']['ahead_commits_truncated'])

        res_cap = inspect(str(self.repo), max_ahead_commits=2)
        wt_cap = {r['path']: r for r in res_cap['worktrees']}[str(self.worktree)]
        self.assertEqual(wt_cap['upstream']['commits_not_in_local_remote_refs'], 4)
        self.assertEqual(len(wt_cap['upstream']['ahead_commits']), 2)
        self.assertTrue(wt_cap['upstream']['ahead_commits_truncated'])

        res_zero = inspect(str(self.repo), max_ahead_commits=0)
        wt_zero = {r['path']: r for r in res_zero['worktrees']}[str(self.worktree)]
        self.assertEqual(wt_zero['upstream']['commits_not_in_local_remote_refs'], 4)
        self.assertEqual(wt_zero['upstream']['ahead_commits'], [])
        self.assertTrue(wt_zero['upstream']['ahead_commits_truncated'])

        for bad in (-1, True, '5'):
            with self.assertRaises(ValueError):
                inspect(str(self.repo), max_ahead_commits=bad)

    def test_filter_worktrees_and_cli_only_preserves_full_repo_completeness(self):
        (self.worktree / 'dirty.txt').write_text('dirty\n')
        res = inspect(str(self.repo))
        filtered = filter_worktrees(res, only=('dirty',))
        self.assertEqual([r['path'] for r in filtered['worktrees']], [str(self.worktree)])
        self.assertEqual(filtered['filter'], {'only': ['dirty'], 'matched_worktrees': 1, 'total_worktrees': 2})
        with self.assertRaises(ValueError):
            filter_worktrees(res, only=('bogus',))

        # CLI --only dirty must still exit 2 and report complete=False when another worktree errors.
        git(self.repo, 'config', 'branch.feature.remote', 'origin')
        git(self.repo, 'config', 'branch.feature.merge', 'refs/heads/missing')
        proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector',
                               str(self.repo), '--only', 'dirty'],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload['complete'])
        self.assertEqual(payload['filter']['matched_worktrees'], 0)
        self.assertEqual(payload['filter']['total_worktrees'], 2)
        self.assertTrue(payload['errors'])

    def test_summary_format_cli_and_api(self):
        (self.worktree / 'dirty.txt').write_text('dirty\n')
        res = inspect(str(self.repo), base='main', max_ahead_commits=0)
        text = format_summary(res)
        self.assertIn('GIT WORKTREE INSPECTOR', text)
        self.assertIn('STATE', text)
        self.assertIn('dirty', text)
        self.assertIn(str(self.worktree), text)

        proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector',
                               str(self.repo), '--only', 'dirty', '--format', 'summary'],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('filter: dirty', proc.stdout)
        self.assertIn(str(self.worktree), proc.stdout)

        err_proc = subprocess.run([sys.executable, '-B', '-m', 'git_worktree_inspector',
                                   str(self.repo), '--base', 'nonexistent', '--format', 'summary'],
                                  cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(err_proc.returncode, 1)
        self.assertIn('ERROR:', err_proc.stderr)


if __name__ == '__main__':
    unittest.main()
