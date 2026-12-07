"""Command-line entry point (`bb-lock` / `blackboard-lock`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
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
from .git_utils import resolve_repo_root
from .mcp_server import run_stdio_server


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="bb-lock",
        description="Zero-LLM plain-language spec lock & blind reverse-translation gate for AI coding agents.",
    )
    ap.add_argument("--version", action="version", version=f"blackboard-lock {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize blackboard specs and .lock.json")
    p_init.add_argument("repo_dir", nargs="?", default=".")
    p_init.add_argument("--lang", choices=["en", "zh"], default="en")
    p_init.add_argument("--with-ci", action="store_true")
    p_init.add_argument("--with-hook", action="store_true")
    p_init.add_argument("--codeowner", default="@repo-owner")

    p_frz = sub.add_parser("freeze", help="Freeze plain-language spec hashes and governance fingerprint")
    p_frz.add_argument("repo_dir", nargs="?", default=".")

    p_bp = sub.add_parser("blind-pack", help="Export module code ONLY (spec hidden) for blind audit")
    p_bp.add_argument("repo_dir", nargs="?", default=".")
    p_bp.add_argument("--module", required=True)

    p_chk = sub.add_parser("check-module", help="Run isolated module tests and stamp check receipt")
    p_chk.add_argument("repo_dir", nargs="?", default=".")
    p_chk.add_argument("--module", required=True)
    p_chk.add_argument("--extra-check-cmd", default="")

    p_ver = sub.add_parser("verify", help="Verify lock integrity, anti-self-grading, and reconcile receipts")
    p_ver.add_argument("repo_dir", nargs="?", default=".")
    p_ver.add_argument("--git-hook", action="store_true")
    p_ver.add_argument("--ci", action="store_true")
    p_ver.add_argument("--base", default=None)
    p_ver.add_argument("--extra-check-cmd", default="")

    p_hk = sub.add_parser("install-hook", help="Install fail-closed .git/hooks/pre-commit hook")
    p_hk.add_argument("repo_dir", nargs="?", default=".")

    p_st = sub.add_parser("status", help="Show JSON status of blackboard lock")
    p_st.add_argument("repo_dir", nargs="?", default=".")

    sub.add_parser("mcp", help="Start zero-dependency stdio MCP server")
    return ap


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "mcp":
        return run_stdio_server()
    if args.cmd == "init":
        info = init_repo(
            Path(args.repo_dir).expanduser().resolve(),
            args.lang,
            args.with_ci,
            args.with_hook,
            codeowner=args.codeowner,
        )
        print(f"[bb-lock] Initialized blackboard in {info['repo']} ({info['board_file']}).")
        return 0
    repo = resolve_repo_root(args.repo_dir, git_hook=getattr(args, "git_hook", False))
    if args.cmd == "install-hook":
        hp = install_git_hook(repo)
        print(f"[bb-lock] Installed pre-commit hook: {hp}")
        return 0
    if args.cmd == "freeze":
        info = freeze_specs(repo)
        print(f"[bb-lock] Frozen {info['board_file']} and {len(info['modules'])} module(s): {', '.join(info['modules'])}")
        return 0
    if args.cmd == "blind-pack":
        print(build_blind_pack(repo, args.module))
        return 0
    if args.cmd == "check-module":
        rec = check_module(repo, args.module, extra_check_cmd=args.extra_check_cmd)
        print(f"[bb-lock] Module {args.module} PASSED (code_tree_sha256={rec['code_tree_sha256'][:12]}).")
        return 0
    if args.cmd == "status":
        print(json.dumps(get_repo_status(repo), ensure_ascii=False, indent=2))
        return 0
    ok, msg = verify_repo(repo, git_hook=args.git_hook, ci=args.ci, base=args.base, extra_check_cmd=args.extra_check_cmd)
    if not ok:
        print(f"[bb-lock BLOCKED] {msg}", file=sys.stderr)
        return BLOCK_EXIT
    print(f"[bb-lock] {msg}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on pass, 10 on governance block, 1 on usage/input error."""
    args = _build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"[bb-lock ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
