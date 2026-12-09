"""Governance rules, root-config guard, isolated test execution, and bilingual reconciliation verification."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .git_utils import has_escaping_symlink, sha256_bytes, sha256_text_bytes
from .templates import BOARD_EN, BOARD_ZH, LOCK_REL

ROOT_CFG: tuple[str, ...] = (
    "pyproject.toml",
    "package.json",
    "package-lock.json",
    "Cargo.toml",
    "go.mod",
    "go.sum",
    "requirements.txt",
    "tsconfig.json",
)
OUTSIDE_COMMON = {
    LOCK_REL,
    BOARD_EN,
    BOARD_ZH,
    "README.md",
    "README.zh-CN.md",
    "LICENSE",
    "NOTICE",
    "CLA.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "SKILL.md",
    ".gitignore",
    ".gitattributes",
    ".mcp.json",
    ".cursor-plugin/plugin.json",
    ".cursor-plugin/marketplace.json",
    ".github/CODEOWNERS",
    ".github/workflows/blackboard-gate.yml",
    *ROOT_CFG,
}
BB_ALLOWED_RE = re.compile(
    r"^blackboard/(?:[^/]+_(?:spec|reconcile|白话正本|反编译白话对账单)\.md|\.receipts/[^/]+_check\.json)$"
)
DOCS_ALLOWED_RE = re.compile(r"^docs/(?:.+/)?[^/]+\.md$")
R_ID_RE = re.compile(r"(?<![A-Za-z0-9])R\d+(?![A-Za-z0-9])")
PLACEHOLDER_TOKENS = ("TODO_LOCK", "TODO_DECOMPILE", "请填写", "<填写", "……")
PLACEHOLDER_ANGLE_RE = re.compile(r"<(?:fill|todo|replace|填写|请|例如|MID|名称|一句话|用纯|64位)[^>\n]*>", re.IGNORECASE)
BAD_RECONCILE_MARKS = (
    "TODO_DECOMPILE",
    "【漏写】",
    "【写歪】",
    "【多写暗岔路】",
    "Verdict: FAIL",
    "结论: FAIL",
    "结论：FAIL",
    "| MISSING |",
    "| DRIFT |",
    "| FAIL |",
)
DANGEROUS_CFG_RE = re.compile(
    r"(?:--(?:baset\w*|junit\w*|rootd\w*|confcut\w*|override\w*|collect\w*|log\w*|debug\w*)\b"
    r"|\b(?:basetemp|cache_dir|junit_family|log_file)\s*="
    r"|\baddopts\s*=[^\n]*?(?:\s-[opc]\b|\s--(?:root|conf|base|junit|over|col|log|debug)))",
    re.IGNORECASE,
)
DANGEROUS_PKG_RE = re.compile(
    r"(?:--(?:basetemp|junitxml|rootdir|confcutdir|log-file|debug)\b"
    r"|\b(?:curl|wget|ssh|nc|rm|mv|eval|bash|zsh)\b|[|;&`]|\.\./|\s+/)",
    re.IGNORECASE,
)
RUNNER_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|pytest|npm|pnpm|node|go|cargo)$")
SHELL_RUNNERS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "cmd", "powershell", "pwsh"}
GO_TEST_FLAG_RE = re.compile(r"^(?:-v|-race|-count=\d+|-timeout=[0-9]+(?:ms|s|m|h)|-run=[A-Za-z0-9_./^$|-]+)$")
PASS_CELL_RE = re.compile(r"\|\s*(?:PASS|通过|一致)\s*\|\s*$")
PY_INTERP_FLAGS = {"-u", "-B", "-s", "-E", "-I", "-P"}
PYTEST_OK_FLAGS = {"-q", "-v", "-vv", "-x", "-s", "--maxfail=1", "--tb=short", "--tb=line", "--tb=no"}
UNITTEST_OK_FLAGS = {"-v", "-q", "-f", "-b"}
NODE_OK_FLAGS = {"--test", "--check"}
STRIP_ENV_KEYS = {
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONHOME",
    "NODE_OPTIONS",
    "NODE_PATH",
    "PYTEST_ADDOPTS",
    "PYTEST_PLUGINS",
    "LD_PRELOAD",
    "DYLD_INSERT_LIBRARIES",
}


def in_mod(rel: str, code_paths: list[str]) -> bool:
    """Return True if rel equals or resides inside any path in code_paths."""
    for cp in code_paths:
        clean_cp = cp.rstrip("/")
        if rel == clean_cp or rel.startswith(clean_cp + "/"):
            return True
    return False


def _valid_allowed_pattern(pat: str) -> bool:
    if not isinstance(pat, str) or not pat.strip():
        return False
    clean = pat.strip()
    return not clean.startswith(("/", "~")) and ".." not in Path(clean).parts and clean not in ("*", "**", "**/*")


def outside_allowed(rel: str, board_rel: str, allowed_paths: list[str] | None = None) -> bool:
    """Return True if rel is a permitted non-module governance, docs, or lock-declared allowed path."""
    if rel == board_rel or rel in OUTSIDE_COMMON:
        return True
    if BB_ALLOWED_RE.match(rel) or DOCS_ALLOWED_RE.match(rel):
        return True
    return any(_valid_allowed_pattern(p) and fnmatch.fnmatchcase(rel, p.strip()) for p in (allowed_paths or []))


def rel_within_paths(path_str: str, code_paths: list[str] | None) -> bool:
    """Validate path_str is relative, has no '..' escape, and stays inside code_paths."""
    if not path_str or path_str.startswith(("/", "~")):
        return False
    if ".." in Path(path_str).parts:
        return False
    return not code_paths or in_mod(path_str, code_paths)


def has_spec_placeholders(text: str, require_rules: bool) -> bool:
    """Return True if spec text is empty, contains unresolved placeholders, or lacks R1..Rn IDs."""
    if not text.strip():
        return True
    if any(tok in text for tok in PLACEHOLDER_TOKENS):
        return True
    if PLACEHOLDER_ANGLE_RE.search(text):
        return True
    return bool(require_rules and not R_ID_RE.search(text))


def root_cfg_err(read_fn: Callable[[Path, str, str | None], bytes | None], repo: Path, ref: str | None) -> str | None:
    """Reject root config files containing test-redirection or shell-chaining tricks."""
    for rel in ("pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", "package.json"):
        raw = read_fn(repo, rel, ref)
        if raw is None:
            continue
        pattern = DANGEROUS_PKG_RE if rel == "package.json" else DANGEROUS_CFG_RE
        match = pattern.search(raw.decode("utf-8", errors="replace"))
        if match:
            snippet = match.group(0).strip()[:60]
            return f"Root config `{rel}` contains unsafe test redirection or shell chaining (`{snippet}`)."
    return None


def _pytest_args_err(args: list[str], code_paths: list[str] | None) -> str | None:
    targets: list[str] = []
    for arg in args:
        if arg.startswith("-"):
            if arg not in PYTEST_OK_FLAGS:
                return f"pytest flag `{arg}` is not in the closed safe allowlist."
        elif not rel_within_paths(arg, code_paths):
            return f"pytest target `{arg}` must stay inside module code_paths."
        else:
            targets.append(arg)
    return None if targets else "pytest check_cmd must explicitly list module test path(s)."


def _unittest_opt_err(opt: str, val: str, code_paths: list[str] | None) -> str | None:
    if opt in ("-s", "-t"):
        return None if rel_within_paths(val, code_paths) else f"unittest `{opt} {val}` must stay inside module code_paths."
    return "unittest `-p` pattern is invalid." if ("/" in val or ".." in val or val.startswith("-")) else None


def _unittest_args_err(args: list[str], code_paths: list[str] | None) -> str | None:
    if not args:
        return "unittest check_cmd must specify test paths or `discover -s <path>`."
    idx = 1 if args[0] == "discover" else 0
    while idx < len(args):
        arg = args[idx]
        if arg in UNITTEST_OK_FLAGS:
            idx += 1
        elif arg in ("-s", "-t", "-p"):
            if idx + 1 >= len(args):
                return f"unittest option `{arg}` is missing a value."
            if err := _unittest_opt_err(arg, args[idx + 1], code_paths):
                return err
            idx += 2
        elif arg.startswith("-") or not rel_within_paths(arg, code_paths):
            return f"unittest argument `{arg}` is outside allowed module scope."
        else:
            idx += 1
    return None


def _python_script_err(script: str, rest: list[str], code_paths: list[str] | None) -> str | None:
    if not (script.endswith(".py") and rel_within_paths(script, code_paths)):
        return "Python test script must reside inside module code_paths."
    if any(a.startswith("-") or not rel_within_paths(a, code_paths) for a in rest):
        return "Python test script arguments cannot escape module code_paths."
    return None


def _python_cmd_err(argv: list[str], code_paths: list[str] | None) -> str | None:
    idx = 1
    while idx < len(argv) and argv[idx] in PY_INTERP_FLAGS:
        idx += 1
    if idx >= len(argv):
        return "Python check_cmd is missing target script or `-m pytest|unittest`."
    if argv[idx] != "-m":
        return _python_script_err(argv[idx], argv[idx + 1 :], code_paths)
    mod = argv[idx + 1] if idx + 1 < len(argv) else ""
    rest = argv[idx + 2 :]
    if mod == "pytest":
        return _pytest_args_err(rest, code_paths)
    if mod == "unittest":
        return _unittest_args_err(rest, code_paths)
    return "Python `-m` check_cmd only allows `pytest` or `unittest`."


def _node_cmd_err(argv: list[str], code_paths: list[str] | None) -> str | None:
    has_target = False
    is_test_mode = "--test" in argv[1:]
    for arg in argv[1:]:
        if arg.startswith("-"):
            if arg not in NODE_OK_FLAGS:
                return f"Node check_cmd flag `{arg}` is forbidden (only --test / --check allowed)."
        elif not rel_within_paths(arg, code_paths):
            return f"Node test path `{arg}` must stay inside module code_paths."
        elif is_test_mode or arg.endswith((".js", ".mjs", ".cjs")):
            has_target = True
    return None if has_target else "Node check_cmd must reference a JS test script (or directory with --test) inside module code_paths."


def _go_test_err(args: list[str], code_paths: list[str] | None) -> str | None:
    has_target = False
    for arg in args:
        if arg.startswith("-"):
            if not GO_TEST_FLAG_RE.match(arg):
                return f"go test flag `{arg}` is not in the safe allowlist (-v, -race, -count=N, -timeout=Ns, -run=...)."
        elif rel_within_paths(arg.removesuffix("/..."), code_paths):
            has_target = True
        else:
            return f"go test target `{arg}` must stay inside module code_paths."
    return None if has_target else "go test check_cmd must specify at least one target inside module code_paths."


def _subrunner_err(runner: str, argv: list[str], code_paths: list[str] | None) -> str | None:
    if runner == "pytest":
        return _pytest_args_err(argv[1:], code_paths)
    if runner == "node":
        return _node_cmd_err(argv, code_paths)
    if runner in ("npm", "pnpm", "cargo"):
        return None if argv == [runner, "test"] else f"`{runner}` check_cmd must be exact `{runner} test`."
    if runner == "go" and argv[:2] == ["go", "test"]:
        return _go_test_err(argv[2:], code_paths)
    return f"Unsupported check_cmd form for `{runner}`."


def _normalize_runner(raw_cmd: str) -> str:
    return re.sub(r"\.exe$", "", raw_cmd, flags=re.IGNORECASE).lower()


def validate_check_cmd(cmd: str, code_paths: list[str] | None) -> tuple[list[str] | None, str]:
    """Parse and validate a module check_cmd against the strict safe-runner allowlist."""
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return None, "check_cmd has invalid shell quoting."
    if not argv:
        return None, "check_cmd is empty."
    if "/" in argv[0] or "\\" in argv[0]:
        return None, "check_cmd runner must be a bare command name on PATH (no directory separators)."
    runner = _normalize_runner(argv[0])
    if not RUNNER_RE.match(runner):
        return None, f"check_cmd runner `{argv[0]}` is not in allowlist."
    err = _python_cmd_err(argv, code_paths) if runner.startswith("python") else _subrunner_err(runner, argv, code_paths)
    return (None, err) if err else (argv, "")


def validate_extra_cmd(cmd: str) -> tuple[list[str] | None, str]:
    """Validate optional --extra-check-cmd (rejects raw shell interpreters and bad quoting)."""
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return None, "extra_check_cmd has invalid shell quoting."
    if not argv:
        return None, "extra_check_cmd is empty."
    base = _normalize_runner(Path(argv[0]).name)
    if base in SHELL_RUNNERS:
        return None, f"extra_check_cmd cannot invoke raw shell interpreter `{argv[0]}`."
    return argv, ""


def _build_isolated_env(iso_repo: Path, iso_tmp: Path, argv: list[str], extra_env: dict[str, str] | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV_KEYS}
    env["TMPDIR"] = str(iso_tmp)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = f"{iso_repo / 'src'}{os.pathsep}{iso_repo}" if (iso_repo / "src").is_dir() else str(iso_repo)
    if "-m" in argv[1:]:
        env["PYTHONSAFEPATH"] = "1"
    if extra_env:
        env.update({k: v.replace("__ISO_REPO__", str(iso_repo)) for k, v in extra_env.items()})
    return env


def run_isolated_check(
    repo: Path, argv: list[str], extra_env: dict[str, str] | None = None, timeout: int = 120
) -> tuple[int, str]:
    """Run check command in a clean temporary copy of repo with sanitized environment."""
    if has_escaping_symlink(repo):
        return 10, "Repository contains a broken or escaping symlink; refusing to run tests."
    with tempfile.TemporaryDirectory(prefix="bb_lock_iso_") as tmp_dir:
        tmp_root = Path(tmp_dir).resolve()
        iso_repo = tmp_root / "repo"
        iso_tmp = tmp_root / "tmp"
        iso_tmp.mkdir()
        shutil.copytree(repo, iso_repo, symlinks=False, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        env = _build_isolated_env(iso_repo, iso_tmp, argv, extra_env)
        exec_argv = list(argv)
        if _normalize_runner(exec_argv[0]) in ("python", "python3"):
            exec_argv[0] = sys.executable
        try:
            proc = subprocess.run(
                exec_argv,
                cwd=iso_repo,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError:
            return 10, f"Test runner `{argv[0]}` not found on PATH."
        except subprocess.TimeoutExpired:
            return 10, f"Isolated check command timed out after {timeout}s."
        msg = (proc.stderr or proc.stdout or "").strip()
        return proc.returncode, msg[:500]


def compute_gov_sha(
    read_fn: Callable[[Path, str, str | None], bytes | None],
    repo: Path,
    board_rel: str,
    board_sha: str,
    mods: dict[str, dict[str, Any]],
    ref: str | None,
    integration_unlocked: bool = False,
    allowed_paths: list[str] | None = None,
) -> str:
    """Compute SHA-256 over governance configuration (board, root configs, allowed_paths, module map)."""
    root_hashes = {f: sha256_text_bytes(b) for f in ROOT_CFG if (b := read_fn(repo, f, ref)) is not None}
    mod_cfg = {
        mid: {k: mod.get(k) for k in ("spec_file", "spec_sha256", "decompile_file", "code_paths", "check_cmd")}
        for mid, mod in sorted(mods.items())
    }
    payload: dict[str, Any] = {
        "board_file": board_rel,
        "board_sha256": board_sha,
        "integration_unlocked": bool(integration_unlocked),
        "root_configs": root_hashes,
        "modules": mod_cfg,
    }
    if allowed_paths:
        payload["allowed_paths"] = sorted(str(p).strip() for p in allowed_paths)
    return sha256_bytes(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def _bad_code_paths(cps: Any) -> bool:
    if not isinstance(cps, list) or not cps:
        return True
    return any(not isinstance(p, str) or p.strip("/") in ("", ".", "..") for p in cps)


def _single_module_err(
    read_fn: Callable[[Path, str, str | None], bytes | None],
    files_fn: Callable[[Path, list[str], str | None], list[str]],
    repo: Path,
    mid: str,
    mod: dict[str, Any],
    ref: str | None,
) -> str | None:
    spec_file = str(mod.get("spec_file", ""))
    cps = mod.get("code_paths")
    cmd = str(mod.get("check_cmd", "")).strip()
    if not spec_file.startswith("blackboard/") or _bad_code_paths(cps):
        return f"Module {mid} has invalid spec_file or code_paths."
    spec_blob = read_fn(repo, spec_file, ref)
    if not spec_blob or sha256_text_bytes(spec_blob) != str(mod.get("spec_sha256", "")):
        return f"Module {mid} spec hash mismatches .lock.json (run `bb-lock freeze` cleanly without code changes)."
    if cmd:
        _, why = validate_check_cmd(cmd, cps)
        return f"Module {mid} check_cmd invalid: {why}" if why else None
    return f"Module {mid} has code files but check_cmd is empty." if files_fn(repo, cps, ref) else None


def _bad_allowed_paths(allowed_paths: Any) -> bool:
    if allowed_paths is None:
        return False
    return not isinstance(allowed_paths, list) or not all(_valid_allowed_pattern(p) for p in allowed_paths)


def check_lock_integrity(
    read_fn: Callable[[Path, str, str | None], bytes | None],
    files_fn: Callable[[Path, list[str], str | None], list[str]],
    repo: Path,
    lock: dict[str, Any],
    ref: str | None,
) -> str | None:
    """Verify board_sha256, governance_sha256, root configs, and all module spec hashes."""
    board_rel = str(lock.get("board_file") or BOARD_EN)
    board_blob = read_fn(repo, board_rel, ref)
    if not board_blob or sha256_text_bytes(board_blob) != lock.get("board_sha256"):
        return f"`{board_rel}` SHA-256 mismatches blackboard/.lock.json."
    mods = lock.get("modules") or {}
    allowed_paths = lock.get("allowed_paths")
    if _bad_allowed_paths(allowed_paths):
        return "Invalid `allowed_paths` in blackboard/.lock.json (must be relative non-wildcard-all glob patterns)."
    expected_gov = compute_gov_sha(
        read_fn,
        repo,
        board_rel,
        lock["board_sha256"],
        mods,
        ref,
        bool(lock.get("integration_unlocked")),
        allowed_paths,
    )
    if lock.get("governance_sha256") != expected_gov:
        return "Governance fingerprint mismatch (root config, allowed_paths, code_paths, or check_cmd changed without `bb-lock freeze`)."
    if cfg_err := root_cfg_err(read_fn, repo, ref):
        return cfg_err
    for mid, mod in sorted(mods.items()):
        if err := _single_module_err(read_fn, files_fn, repo, mid, mod, ref):
            return err
    return None


def _reconcile_table_err(spec_txt: str, table_sec: str) -> str | None:
    required = sorted(set(R_ID_RE.findall(spec_txt)))
    missing = [
        r for r in required if not re.search(rf"(?m)^\|\s*{re.escape(r)}\s*\|[^|\n]+\|\s*(?:PASS|通过|一致)\s*\|\s*$", table_sec)
    ]
    for ln in table_sec.splitlines():
        stripped = ln.strip()
        if re.match(r"^\|\s*R\d+\s*\|", stripped) and not PASS_CELL_RE.search(stripped):
            return "Reconciliation table contains an R-clause row not marked PASS (or 通过/一致)."
    return f"Reconciliation table missing PASS rows for: {', '.join(missing)}" if missing else None


def check_reconcile_sheet(reconcile_txt: str, spec_txt: str, spec_sha: str, code_sha: str) -> str | None:
    """Validate blind reverse-translation reconciliation sheet (supports English and Chinese formats)."""
    for bad in BAD_RECONCILE_MARKS:
        if bad in reconcile_txt:
            return f"Reconciliation sheet still contains unresolved mark `{bad}`."
    checks = (
        (r"##\s*(?:1\.|一、)", "missing Section 1 (plain-language reverse translation)"),
        (r"##\s*(?:2\.|二、)", "missing Section 2 (line-by-line reconciliation table)"),
        (rf"(?:Spec SHA-256|对应白话正本指纹)\s*[:：]\s*{re.escape(spec_sha)}\b", "spec SHA-256 mismatch"),
        (rf"(?:Code Tree SHA-256|对应模块代码指纹)\s*[:：]\s*{re.escape(code_sha)}\b", "code tree SHA-256 is stale"),
        (r"(?:Verdict|逐条对账结论)\s*[:：]\s*PASS\b", "missing explicit `Verdict: PASS`"),
        (
            r"(?:Independent Reviewer Session|反编译独立窗口标识)[ \t]*[:：][ \t]*(?!.*(?:TODO|<))[^\n]*\S",
            "missing independent clean-session reviewer ID",
        ),
    )
    for pat, msg in checks:
        if not re.search(pat, reconcile_txt):
            return f"Reconciliation audit failed: {msg}."
    parts = re.split(r"##\s*(?:2\.|二、)[^\n]*\n", reconcile_txt, maxsplit=1)
    if len(parts) < 2:
        return "Reconciliation audit failed: missing Section 2 table body."
    return _reconcile_table_err(spec_txt, parts[1])
