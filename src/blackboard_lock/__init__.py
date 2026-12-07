"""blackboard-lock: Zero-LLM plain-language spec lock and blind reverse-translation audit gate for AI coding agents."""

from __future__ import annotations

from .engine import (
    BLOCK_EXIT,
    build_blind_pack,
    check_module,
    freeze_specs,
    get_repo_status,
    init_repo,
    install_git_hook,
    verify_repo,
)

__version__ = "0.1.0"
__all__ = [
    "BLOCK_EXIT",
    "__version__",
    "build_blind_pack",
    "check_module",
    "freeze_specs",
    "get_repo_status",
    "init_repo",
    "install_git_hook",
    "verify_repo",
]
