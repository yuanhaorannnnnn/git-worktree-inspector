"""Local Git worktree inspection for agent tools."""
from .core import GitError, SCHEMA_VERSION, VALID_FILTERS, filter_worktrees, format_summary, inspect

__version__ = '0.1.0'

__all__ = ['GitError', 'SCHEMA_VERSION', 'VALID_FILTERS', '__version__', 'filter_worktrees', 'format_summary', 'inspect']
