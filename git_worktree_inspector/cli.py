"""Machine-readable command-line entry point."""
import argparse
import json
import sys
from typing import Any
from .core import GitError, SCHEMA_VERSION, VALID_FILTERS, filter_worktrees, format_summary, inspect
from . import __version__


def _json_safe(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode('utf-8', 'replace').decode('utf-8')
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {_json_safe(k): _json_safe(v) for k, v in value.items()}
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description='Inspect local Git worktrees without modifying them.')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    parser.add_argument('repository', help='Path within a non-bare Git worktree')
    parser.add_argument('--base', help='Optional local Git commit/ref for committed-tree comparison')
    parser.add_argument('--timeout', type=float, default=30, help='Timeout in seconds per Git command (default 30)')
    parser.add_argument('--max-ahead-commits', type=int, default=None, metavar='N',
                        help='Cap ahead_commits list per worktree (0 omits SHAs while preserving counts)')
    parser.add_argument('--only', action='append', choices=VALID_FILTERS, default=[],
                        help='Filter displayed worktrees (repeatable; exit code and complete still reflect the full repo)')
    parser.add_argument('--format', choices=('json', 'summary'), default='json',
                        help='Output format: json (default) or compact monospace summary')
    args = parser.parse_args()
    try:
        result = inspect(args.repository, base=args.base, timeout=args.timeout,
                         max_ahead_commits=args.max_ahead_commits)
        if args.only:
            result = filter_worktrees(result, only=args.only)
    except (GitError, ValueError) as exc:
        if args.format == 'summary':
            print(f'ERROR: {_json_safe(str(exc))}', file=sys.stderr)
        else:
            print(json.dumps(_json_safe({'schema_version': SCHEMA_VERSION, 'complete': False, 'error': str(exc)}), ensure_ascii=True))
        return 1
    if args.format == 'summary':
        print(_json_safe(format_summary(result)))
    else:
        print(json.dumps(_json_safe(result), ensure_ascii=True, indent=2))
    return 0 if result['complete'] else 2
