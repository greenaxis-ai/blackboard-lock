"""Safe Git blob readers, staged-tree hashing, and symlink-escape scanners (zero shell=True)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

SKIP_NAMES = {".DS_Store", "Thumbs.db"}


def _git_bin() -> str:
    return shutil.which("git") or "/usr/bin/git"


def sha256_bytes(data: bytes) -> str:
    """Compute lowercase SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text_bytes(data: bytes) -> str:
    """Compute lowercase SHA-256 hex digest with CRLF normalized to LF for cross-platform text files."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run git command safely with quotepath disabled and UTF-8 decoding."""
    cmd = [_git_bin(), "-c", "core.quotepath=false", *args]
    return subprocess.run(cmd, check=False, cwd=cwd, text=True, encoding="utf-8", errors="replace", capture_output=True)


def clean_rel(rel: str) -> bool:
    """Filter out OS junk files and .git metadata paths."""
    if not rel or rel.startswith(".git/"):
        return False
    return Path(rel).name not in SKIP_NAMES


def resolve_repo_root(raw: str | Path, git_hook: bool = False) -> Path:
    """Resolve repository root directory (preferring git toplevel when inside a git repo)."""
    base = Path(raw).expanduser().resolve()
    has_lock = (base / "blackboard" / ".lock.json").is_file()
    if git_hook or not has_lock:
        res = run_git(["rev-parse", "--show-toplevel"], base)
        if res.returncode == 0 and res.stdout.strip():
            return Path(res.stdout.strip()).resolve()
    return base


def read_blob(repo: Path, rel: str, ref: str | None) -> bytes | None:
    """Read file bytes from git ref ('' = index/staged, 'HEAD' or commit SHA) or from disk (None)."""
    if ref is not None:
        proc = subprocess.run(
            [_git_bin(), "-C", str(repo), "show", f"{ref}:{rel}"],
            check=False,
            capture_output=True,
        )
        return proc.stdout if proc.returncode == 0 else None
    target = repo / rel
    return target.read_bytes() if target.is_file() else None


def walk_disk(repo: Path, rel_paths: list[str]) -> list[str]:
    """List regular non-symlink files on disk under rel_paths excluding .git."""
    out: list[str] = []
    for rel in rel_paths:
        target = repo / rel
        if target.is_symlink():
            continue
        if target.is_file():
            items = [target]
        elif target.is_dir():
            items = [p for p in target.rglob("*") if not p.is_symlink() and p.is_file()]
        else:
            items = []
        for item in items:
            posix = item.relative_to(repo).as_posix()
            if clean_rel(posix):
                out.append(posix)
    return sorted(set(out))


def list_module_files(repo: Path, code_paths: list[str], ref: str | None) -> list[str]:
    """List files belonging to code_paths at the given git ref or working tree."""
    if not code_paths:
        return []
    if ref is not None and ref != "":
        res = run_git(["ls-tree", "-r", "--name-only", ref, "--", *code_paths], repo)
        raw = res.stdout.splitlines() if res.returncode == 0 else []
    elif ref == "" or (repo / ".git").exists():
        res = run_git(["ls-files", "--cached", "--", *code_paths], repo)
        raw = res.stdout.splitlines() if res.returncode == 0 else []
    else:
        raw = walk_disk(repo, code_paths)
    return sorted({p for p in raw if clean_rel(p)})


def list_repo_tracked(repo: Path, ref: str | None) -> list[str]:
    """List all tracked files in repository at ref (or disk files if non-git)."""
    if ref is not None and ref != "":
        res = run_git(["ls-tree", "-r", "--name-only", ref], repo)
        raw = res.stdout.splitlines() if res.returncode == 0 else []
    elif ref == "" or (repo / ".git").exists():
        res = run_git(["ls-files", "--cached"], repo)
        raw = res.stdout.splitlines() if res.returncode == 0 else []
    else:
        raw = walk_disk(repo, ["."])
    return sorted({p for p in raw if clean_rel(p)})


def compute_code_tree_sha(repo: Path, code_paths: list[str], ref: str | None) -> str:
    """Compute deterministic SHA-256 over sorted (relpath, blob) pairs (CRLF-normalized for text files)."""
    digest = hashlib.sha256()
    for rel in list_module_files(repo, code_paths, ref):
        data = read_blob(repo, rel, ref)
        if data is not None:
            norm = data if b"\0" in data else data.replace(b"\r\n", b"\n")
            digest.update(rel.encode("utf-8") + b"\0" + norm + b"\0")
    return digest.hexdigest()


def _is_bad_symlink(path: Path, root: Path) -> bool:
    try:
        return not path.resolve(strict=True).is_relative_to(root)
    except (OSError, RuntimeError):
        return True


def has_escaping_symlink(repo: Path) -> bool:
    """Return True if any symlink inside repo is broken or points outside repo root."""
    root = repo.resolve()
    for entry in repo.rglob("*"):
        rel_parts = entry.relative_to(repo).parts
        if ".git" in rel_parts:
            continue
        if entry.is_symlink() and _is_bad_symlink(entry, root):
            return True
    return False


def is_module_dirty(repo: Path, code_paths: list[str]) -> bool:
    """Return True if module paths have unstaged edits or untracked files."""
    if not (repo / ".git").exists() or not code_paths:
        return False
    res = run_git(["status", "--porcelain", "--untracked-files=all", "--", *code_paths], repo)
    for line in res.stdout.splitlines():
        if len(line) < 4:
            continue
        fname = Path(line[3:]).name
        if fname in SKIP_NAMES:
            continue
        if line[:2] == "??" or line[1:2] != " ":
            return True
    return False


def dirty_root_config(repo: Path, root_cfg: tuple[str, ...]) -> str | None:
    """Return first root config file with unstaged edits or untracked status (CRLF-safe)."""
    if not (repo / ".git").exists():
        return None
    existing = [rel for rel in root_cfg if (repo / rel).is_file()]
    if not existing:
        return None
    res = run_git(["status", "--porcelain", "--untracked-files=all", "--", *existing], repo)
    for line in res.stdout.splitlines():
        if len(line) >= 4 and (line[:2] == "??" or line[1:2] != " "):
            return line[3:].strip()
    return None


def staged_changed_files(repo: Path) -> list[str]:
    """Return paths staged for commit."""
    res = run_git(["diff", "--cached", "--name-only", "--no-renames"], repo)
    return [ln for ln in res.stdout.splitlines() if clean_rel(ln)]


def has_head_commit(repo: Path) -> bool:
    """Return True if repo has at least one commit reachable from HEAD."""
    res = run_git(["rev-parse", "--verify", "HEAD"], repo)
    return res.returncode == 0 and bool(res.stdout.strip())


def commit_parents(repo: Path, sha: str) -> list[str]:
    """Return parent commit SHAs for sha (empty for root commit, >1 for merge commit)."""
    res = run_git(["rev-parse", f"{sha}^@"], repo)
    return [p.strip() for p in res.stdout.splitlines() if p.strip()] if res.returncode == 0 else []


def configured_hooks_dir(repo: Path) -> tuple[Path, bool]:
    """Return (hooks_dir, is_custom_hooks_path) respecting git core.hooksPath."""
    res = run_git(["config", "--get", "core.hooksPath"], repo)
    raw = res.stdout.strip() if res.returncode == 0 else ""
    if raw:
        hp = Path(raw).expanduser()
        return (hp if hp.is_absolute() else (repo / hp)).resolve(), True
    return (repo / ".git" / "hooks"), False
