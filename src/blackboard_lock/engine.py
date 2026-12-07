"""Core workflow engine: init, freeze, blind-pack, check-module, verify (git-hook & CI), and install-hook."""

from __future__ import annotations

import json
import stat
import time
from pathlib import Path
from typing import Any

from .git_utils import (
    clean_rel,
    commit_parents,
    compute_code_tree_sha,
    configured_hooks_dir,
    has_escaping_symlink,
    has_head_commit,
    is_module_dirty,
    list_module_files,
    list_repo_tracked,
    read_blob,
    run_git,
    sha256_bytes,
    staged_changed_files,
    walk_disk,
)
from .gov import (
    ROOT_CFG,
    check_lock_integrity,
    check_reconcile_sheet,
    compute_gov_sha,
    has_spec_placeholders,
    in_mod,
    outside_allowed,
    root_cfg_err,
    run_isolated_check,
    validate_check_cmd,
    validate_extra_cmd,
)
from .templates import (
    BOARD_EN,
    BOARD_ZH,
    CI_WORKFLOW_YML,
    LOCK_REL,
    PRE_COMMIT_HOOK_MARKER,
    PRE_COMMIT_HOOK_SNIPPET,
    build_codeowners,
    get_scaffold,
)

BLOCK_EXIT = 10


def _load_json_dict(raw: bytes | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        obj = json.loads(raw.decode("utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def _board_rel(lock: dict[str, Any], repo: Path) -> str:
    if lock.get("board_file"):
        return str(lock["board_file"])
    return BOARD_ZH if (repo / BOARD_ZH).is_file() else BOARD_EN


def install_git_hook(repo: Path) -> Path:
    """Install or append the fail-closed pre-commit hook safely (respecting core.hooksPath)."""
    hooks_dir, is_custom = configured_hooks_dir(repo)
    if not hooks_dir.is_dir():
        if is_custom:
            hooks_dir.mkdir(parents=True, exist_ok=True)
        else:
            raise RuntimeError(f"`{repo}` is not a Git repository (missing .git/hooks). Run `git init` first.")
    hook_path = hooks_dir / "pre-commit"
    if hook_path.is_file():
        existing = hook_path.read_text(encoding="utf-8", errors="ignore")
        if PRE_COMMIT_HOOK_MARKER in existing:
            return hook_path
        backup = hooks_dir / f"pre-commit.bak-{int(time.time())}"
        backup.write_text(existing, encoding="utf-8")
        content = existing.rstrip() + "\n\n" + PRE_COMMIT_HOOK_SNIPPET
    else:
        content = "#!/usr/bin/env sh\nset -e\n\n" + PRE_COMMIT_HOOK_SNIPPET
    hook_path.write_text(content, encoding="utf-8")
    hook_path.chmod(hook_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook_path


def init_repo(
    repo: Path,
    lang: str = "en",
    with_ci: bool = False,
    with_hook: bool = False,
    codeowner: str = "@repo-owner",
) -> dict[str, Any]:
    """Scaffold blackboard plain-language specs, .lock.json, and optional CI / pre-commit hook."""
    board_rel, tpl_files, initial_mods = get_scaffold(lang)
    for rel_dir in ("blackboard/.receipts", "src/m01", "tests/m01"):
        (repo / rel_dir).mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for rel, txt in tpl_files.items():
        target = repo / rel
        if not target.exists():
            target.write_text(txt, encoding="utf-8")
            created.append(rel)
    lock_path = repo / LOCK_REL
    if not lock_path.exists():
        lock = {
            "version": 1,
            "board_file": board_rel,
            "integration_unlocked": False,
            "allowed_paths": [".github/workflows/*.yml"],
            "board_sha256": "",
            "governance_sha256": "",
            "modules": initial_mods,
        }
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        created.append(LOCK_REL)
    if with_ci:
        gh_dir = repo / ".github" / "workflows"
        gh_dir.mkdir(parents=True, exist_ok=True)
        (repo / ".github" / "CODEOWNERS").write_text(build_codeowners(board_rel, ROOT_CFG, codeowner), encoding="utf-8")
        (gh_dir / "blackboard-gate.yml").write_text(CI_WORKFLOW_YML, encoding="utf-8")
        created.extend([".github/CODEOWNERS", ".github/workflows/blackboard-gate.yml"])
    hook_installed = str(install_git_hook(repo)) if with_hook else ""
    return {"repo": str(repo), "board_file": board_rel, "created": created, "hook": hook_installed}


def _discover_new_specs(repo: Path, mods: dict[str, dict[str, Any]]) -> None:
    known = {m.get("spec_file") for m in mods.values()}
    bb_dir = repo / "blackboard"
    patterns = ("*_spec.md", "*_白话正本.md")
    for pat in patterns:
        for spec_path in sorted(bb_dir.glob(pat)):
            rel = spec_path.relative_to(repo).as_posix()
            if rel in known:
                continue
            mid = spec_path.name.split("_", 1)[0]
            reconcile_name = f"{mid}_反编译白话对账单.md" if pat.endswith("白话正本.md") else f"{mid}_reconcile.md"
            mods[mid] = {
                "name": mid,
                "spec_file": rel,
                "spec_sha256": "",
                "decompile_file": f"blackboard/{reconcile_name}",
                "code_paths": [f"src/{mid.lower()}", f"tests/{mid.lower()}"],
                "check_cmd": f"pytest -q tests/{mid.lower()}",
            }


def freeze_specs(repo: Path) -> dict[str, Any]:
    """Freeze board_sha256, all module spec_sha256 values, and governance_sha256 into .lock.json."""
    lock_path = repo / LOCK_REL
    if not lock_path.is_file():
        raise ValueError("Missing blackboard/.lock.json. Run `bb-lock init` first.")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    board_rel = _board_rel(lock, repo)
    board_path = repo / board_rel
    if not board_path.is_file() or has_spec_placeholders(board_path.read_text(encoding="utf-8"), require_rules=False):
        raise ValueError(f"`{board_rel}` is missing or still contains unresolved placeholders (TODO_LOCK / 请填写).")
    lock["board_file"] = board_rel
    lock["board_sha256"] = sha256_bytes(board_path.read_bytes())
    mods = lock.setdefault("modules", {})
    _discover_new_specs(repo, mods)
    for mid, mod in sorted(mods.items()):
        sp = repo / mod["spec_file"]
        if not sp.is_file() or has_spec_placeholders(sp.read_text(encoding="utf-8"), require_rules=True):
            raise ValueError(f"Module {mid} spec `{mod['spec_file']}` is missing, has placeholders, or lacks R1/R2 IDs.")
        mod["spec_sha256"] = sha256_bytes(sp.read_bytes())
    lock["governance_sha256"] = compute_gov_sha(
        read_blob,
        repo,
        board_rel,
        lock["board_sha256"],
        mods,
        None,
        bool(lock.get("integration_unlocked")),
        lock.get("allowed_paths"),
    )
    lock["frozen_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"board_file": board_rel, "board_sha256": lock["board_sha256"], "modules": sorted(mods.keys())}


def build_blind_pack(repo: Path, module_id: str) -> str:
    """Bundle module source/tests ONLY (specs physically hidden) for blind reverse-translation audit."""
    lock = _load_json_dict(read_blob(repo, LOCK_REL, None))
    mod = (lock.get("modules") or {}).get(module_id)
    if not mod:
        raise ValueError(f"Module `{module_id}` not found in blackboard/.lock.json.")
    if has_escaping_symlink(repo):
        raise RuntimeError("Repository contains a broken or escaping symlink; refusing to bundle code.")
    cps = mod.get("code_paths") or []
    ref = "" if (repo / ".git").exists() else None
    code_sha = compute_code_tree_sha(repo, cps, ref)
    lines = [
        f"# Module {module_id} — Blind Reverse-Translation Bundle (Spec Intentionally Hidden)",
        f"- Code Tree SHA-256: `{code_sha}`",
        "",
        "Instructions for an **independent clean AI session** (do NOT open the spec yet):",
        "1. Read ONLY the code below and describe in plain language what it actually does on normal inputs.",
        "2. List every boundary/error condition and how it fails or blocks.",
        "3. Call out any undocumented side effects, hidden branches, or extra files.",
        "4. Paste your plain-language summary into Section 1 of the reconcile sheet, then open the locked spec and fill Section 2 row-by-row (R1..Rn).",
        "",
    ]
    for rel in list_module_files(repo, cps, ref):
        body = (read_blob(repo, rel, ref) or b"").decode("utf-8", errors="replace").rstrip()
        lines.extend([f"## File: `{rel}`", "```", body, "```", ""])
    return "\n".join(lines)


def _disk_unmanaged_err(
    repo: Path, board_rel: str, mods: dict[str, dict[str, Any]], allowed_paths: list[str] | None
) -> str | None:
    if has_escaping_symlink(repo):
        return "Repository contains a broken or escaping symlink; blocked for safety."
    all_cps = [cp for m in mods.values() for cp in (m.get("code_paths") or [])]
    for rel in walk_disk(repo, ["."]):
        if not in_mod(rel, all_cps) and not outside_allowed(rel, board_rel, allowed_paths):
            return (
                f"Unmanaged file blocked: `{rel}` is outside declared module code_paths "
                "(add it to `allowed_paths` in blackboard/.lock.json and re-run `bb-lock freeze`)."
            )
    return None


def _run_extra_hook(repo: Path, extra_check_cmd: str, module_id: str) -> str | None:
    if not extra_check_cmd.strip():
        return None
    argv, why = validate_extra_cmd(extra_check_cmd)
    if not argv:
        return f"External check hook rejected: {why}"
    rc, msg = run_isolated_check(
        repo,
        argv,
        extra_env={"BB_LOCK_MODULE": module_id, "BB_LOCK_REPO": "__ISO_REPO__"},
        timeout=60,
    )
    return f"External check hook rejected module {module_id}: {msg[:300]}" if rc != 0 else None


def _pre_check_module_err(
    repo: Path,
    module_id: str,
    mod: dict[str, Any],
    board_rel: str,
    mods: dict[str, dict[str, Any]],
    allowed_paths: list[str] | None,
) -> str | None:
    spec_path = repo / mod["spec_file"]
    cps = mod.get("code_paths") or []
    if not spec_path.is_file() or sha256_bytes(spec_path.read_bytes()) != mod.get("spec_sha256"):
        return f"Module {module_id} spec SHA-256 does not match .lock.json."
    if is_module_dirty(repo, cps):
        return f"Module {module_id} has unstaged or untracked files. Stage them with `git add` first."
    return _disk_unmanaged_err(repo, board_rel, mods, allowed_paths) or root_cfg_err(read_blob, repo, None)


def check_module(repo: Path, module_id: str, extra_check_cmd: str = "") -> dict[str, Any]:
    """Run isolated verification for one module and write its tamper-evident receipt."""
    lock = _load_json_dict(read_blob(repo, LOCK_REL, None))
    mods = lock.get("modules") or {}
    mod = mods.get(module_id)
    if not mod:
        raise ValueError(f"Module `{module_id}` not found in blackboard/.lock.json.")
    if err := _pre_check_module_err(repo, module_id, mod, _board_rel(lock, repo), mods, lock.get("allowed_paths")):
        raise RuntimeError(err)
    cps = mod.get("code_paths") or []
    argv, why = validate_check_cmd(str(mod.get("check_cmd") or ""), cps)
    if not argv:
        raise RuntimeError(f"Module {module_id} invalid check_cmd: {why}")
    rc, msg = run_isolated_check(repo, argv)
    if rc != 0:
        raise RuntimeError(f"Module {module_id} isolated test run failed (exit {rc}): {msg}")
    if eerr := _run_extra_hook(repo, extra_check_cmd, module_id):
        raise RuntimeError(eerr)
    ref = "" if (repo / ".git").exists() else None
    code_sha = compute_code_tree_sha(repo, cps, ref)
    receipt = {
        "module": module_id,
        "exit_code": 0,
        "spec_sha256": mod["spec_sha256"],
        "code_tree_sha256": code_sha,
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    rec_path = repo / "blackboard" / ".receipts" / f"{module_id}_check.json"
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    rec_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return receipt


def _unmanaged_tracked_err(
    repo: Path, board_rel: str, mods: dict[str, dict[str, Any]], allowed_paths: list[str] | None, ref: str | None
) -> str | None:
    if ref is None and has_escaping_symlink(repo):
        return "Repository contains a broken or escaping symlink; blocked for safety."
    all_cps = [cp for m in mods.values() for cp in (m.get("code_paths") or [])]
    for rel in list_repo_tracked(repo, ref):
        if not in_mod(rel, all_cps) and not outside_allowed(rel, board_rel, allowed_paths):
            return (
                f"Non-whitelisted tracked path blocked: `{rel}` "
                "(add it to `allowed_paths` in blackboard/.lock.json and re-run `bb-lock freeze`)."
            )
    return None


def _watched_changed(repo: Path, watched: list[str], changed: list[str], cmp_ref: str | None) -> bool:
    if any(w in changed for w in watched):
        return True
    if not cmp_ref or read_blob(repo, LOCK_REL, cmp_ref) is None:
        return False
    return any(read_blob(repo, w, "") != read_blob(repo, w, cmp_ref) for w in watched)


def _diff_policy_err(
    repo: Path,
    lock: dict[str, Any],
    board_rel: str,
    mods: dict[str, dict[str, Any]],
    changed: list[str],
    cmp_ref: str | None,
) -> str | None:
    touched = [mid for mid, m in mods.items() if any(in_mod(f, m.get("code_paths") or []) for f in changed)]
    if not touched:
        return None
    watched = [
        LOCK_REL,
        board_rel,
        ".github/CODEOWNERS",
        ".github/workflows/blackboard-gate.yml",
        *ROOT_CFG,
        *[str(m["spec_file"]) for m in mods.values()],
    ]
    if _watched_changed(repo, watched, changed, cmp_ref):
        return "Anti-Self-Grading Lock: cannot modify specs, BLACKBOARD, .lock.json, root configs, or CI gate in a code commit."
    if len(touched) > 1 and not lock.get("integration_unlocked"):
        return f"Single-Module Isolation Lock: one commit cannot touch multiple modules ({', '.join(sorted(touched))})."
    return None


def _unlock_premature_err(repo: Path, lock: dict[str, Any], mods: dict[str, dict[str, Any]], ref: str | None) -> str | None:
    if not lock.get("integration_unlocked"):
        return None
    empty = [mid for mid, m in sorted(mods.items()) if not list_module_files(repo, m.get("code_paths") or [], ref)]
    return f"Cannot enable integration_unlocked while modules have no code: {', '.join(empty)}." if empty else None


def _verify_one_module(repo: Path, mid: str, mod: dict[str, Any], ref: str | None) -> str | None:
    cps = mod.get("code_paths") or []
    code_sha = compute_code_tree_sha(repo, cps, ref)
    rec = _load_json_dict(read_blob(repo, f"blackboard/.receipts/{mid}_check.json", ref))
    if rec.get("exit_code") != 0 or rec.get("spec_sha256") != mod.get("spec_sha256") or rec.get("code_tree_sha256") != code_sha:
        return f"Module {mid} check receipt missing or stale (re-run `bb-lock check-module --module {mid}` and stage receipt)."
    decompile_rel = str(mod.get("decompile_file") or f"blackboard/{mid}_reconcile.md")
    rec_blob = read_blob(repo, decompile_rel, ref)
    spec_blob = read_blob(repo, str(mod["spec_file"]), ref)
    if not (rec_blob and spec_blob):
        return f"Module {mid} is missing its spec or blind reconciliation sheet."
    return check_reconcile_sheet(
        rec_blob.decode("utf-8", errors="replace"),
        spec_blob.decode("utf-8", errors="replace"),
        str(mod["spec_sha256"]),
        code_sha,
    )


def _merge_evil_files(repo: Path, sha: str, parents: list[str]) -> list[str] | None:
    dt = run_git(["diff-tree", "-m", "--no-commit-id", "--name-only", "--no-renames", "-r", sha], repo)
    if dt.returncode != 0:
        return None
    union_files = sorted({p for p in dt.stdout.splitlines() if clean_rel(p)})
    evil: list[str] = []
    for rel in union_files:
        merged_blob = read_blob(repo, rel, sha)
        if all(read_blob(repo, rel, p) != merged_blob for p in parents):
            evil.append(rel)
    return evil


def _commit_changed_files(repo: Path, sha: str, parents: list[str]) -> list[str] | None:
    if len(parents) > 1:
        return _merge_evil_files(repo, sha, parents)
    dt = run_git(["diff-tree", "--root", "--no-commit-id", "--name-only", "--no-renames", "-r", sha], repo)
    return [p for p in dt.stdout.splitlines() if clean_rel(p)] if dt.returncode == 0 else None


def _ci_single_commit_err(repo: Path, sha: str, lk: dict[str, Any], head_lock: dict[str, Any]) -> str | None:
    board_rel = _board_rel(lk, repo)
    mods = lk.get("modules") or {}
    if err := (check_lock_integrity(read_blob, list_module_files, repo, lk, sha) or _unlock_premature_err(repo, lk, mods, sha)):
        return f"Commit {sha[:7]} governance error: {err}"
    if lk.get("integration_unlocked") and not head_lock.get("integration_unlocked"):
        return f"Commit {sha[:7]} toggled integration_unlocked on and later disabled it."
    parents = commit_parents(repo, sha)
    if not parents:
        return None
    files = _commit_changed_files(repo, sha, parents)
    if files is None:
        return f"Commit {sha[:7]} diff-tree check failed."
    derr = _diff_policy_err(repo, lk, board_rel, mods, files, None)
    return f"Commit {sha[:7]} violation: {derr}" if derr else None


def _ci_rev_range(repo: Path, base: str | None) -> list[str]:
    if base:
        return ["rev-list", "--reverse", f"{base}..HEAD"]
    first = run_git(["log", "--reverse", "--format=%H", "--diff-filter=A", "--", LOCK_REL], repo)
    first_shas = [s.strip() for s in first.stdout.splitlines() if s.strip()]
    if first_shas:
        parents = commit_parents(repo, first_shas[0])
        if parents:
            return ["rev-list", "--reverse", f"{parents[0]}..HEAD"]
    return ["rev-list", "--reverse", "HEAD"]


def _ci_history_err(repo: Path, base: str | None, head_lock: dict[str, Any]) -> str | None:
    res = run_git(_ci_rev_range(repo, base), repo)
    if res.returncode != 0:
        return f"CI commit-history audit failed for base `{base}`."
    seen_bb = bool(base and read_blob(repo, LOCK_REL, base) is not None)
    for sha in res.stdout.splitlines():
        lk = _load_json_dict(read_blob(repo, LOCK_REL, sha))
        if not lk:
            if seen_bb:
                return f"Commit {sha[:7]} deleted or corrupted blackboard/.lock.json."
            continue
        seen_bb = True
        if err := _ci_single_commit_err(repo, sha, lk, head_lock):
            return err
    return None


def _is_module_touched(mid: str, mod: dict[str, Any], changed: list[str]) -> bool:
    rec_rel = f"blackboard/.receipts/{mid}_check.json"
    dec_rel = str(mod.get("decompile_file") or f"blackboard/{mid}_reconcile.md")
    cps = mod.get("code_paths") or []
    return any(in_mod(f, cps) or f in (rec_rel, dec_rel) for f in changed)


def _target_modules(
    repo: Path,
    lock: dict[str, Any],
    mods: dict[str, dict[str, Any]],
    changed: list[str],
    git_hook: bool,
    ref: str | None,
) -> list[str]:
    check_all = (not git_hook) or bool(lock.get("integration_unlocked"))
    return [
        mid
        for mid, mod in sorted(mods.items())
        if list_module_files(repo, mod.get("code_paths") or [], ref) and (check_all or _is_module_touched(mid, mod, changed))
    ]


def _has_blackboard(repo: Path, ref: str | None, git_hook: bool, ci: bool) -> bool:
    for rel in (LOCK_REL, BOARD_EN, BOARD_ZH):
        if (repo / rel).exists() or read_blob(repo, rel, ref) is not None:
            return True
        if git_hook and read_blob(repo, rel, "HEAD") is not None:
            return True
    if ci:
        log = run_git(["log", "--all", "--full-history", "-n", "1", "--", LOCK_REL, BOARD_EN, BOARD_ZH], repo)
        return bool(log.stdout.strip())
    return False


def _verify_ci_module_run(
    repo: Path,
    mid: str,
    mod: dict[str, Any],
    board_rel: str,
    mods: dict[str, dict[str, Any]],
    allowed_paths: list[str] | None,
) -> str | None:
    if uerr := _disk_unmanaged_err(repo, board_rel, mods, allowed_paths):
        return uerr
    argv, why = validate_check_cmd(str(mod.get("check_cmd") or ""), mod.get("code_paths") or [])
    if not argv:
        return f"Module {mid} CI check_cmd invalid: {why}"
    rc, msg = run_isolated_check(repo, argv)
    return f"Module {mid} CI isolated test failed (exit {rc}): {msg}" if rc != 0 else None


def _verify_targets(
    repo: Path,
    targets: list[str],
    mods: dict[str, dict[str, Any]],
    board_rel: str,
    allowed_paths: list[str] | None,
    ref: str | None,
    ci: bool,
    extra_check_cmd: str,
) -> str | None:
    for mid in targets:
        if merr := _verify_one_module(repo, mid, mods[mid], ref):
            return merr
        if ci and (cerr := _verify_ci_module_run(repo, mid, mods[mid], board_rel, mods, allowed_paths)):
            return cerr
        if eerr := _run_extra_hook(repo, extra_check_cmd, mid):
            return eerr
    return None


def _unstaged_root_cfg_err(repo: Path) -> str | None:
    for rel in ROOT_CFG:
        if read_blob(repo, rel, None) != read_blob(repo, rel, ""):
            return (
                f"Root config `{rel}` on disk differs from staged index "
                "(stage it with `git add` or re-run `bb-lock freeze` before committing)."
            )
    return None


def _lock_and_paths_err(
    repo: Path, lock: dict[str, Any], board_rel: str, mods: dict[str, dict[str, Any]], ref: str | None
) -> str | None:
    return (
        check_lock_integrity(read_blob, list_module_files, repo, lock, ref)
        or _unmanaged_tracked_err(repo, board_rel, mods, lock.get("allowed_paths"), ref)
        or _unlock_premature_err(repo, lock, mods, ref)
    )


def _pre_verify_err(
    repo: Path,
    lock: dict[str, Any],
    board_rel: str,
    mods: dict[str, dict[str, Any]],
    changed: list[str],
    git_hook: bool,
    ci: bool,
    base: str | None,
    ref: str | None,
) -> str | None:
    if git_hook and (rc_err := _unstaged_root_cfg_err(repo)):
        return rc_err
    if err := _lock_and_paths_err(repo, lock, board_rel, mods, ref):
        return err
    if git_hook and changed and has_head_commit(repo) and (err := _diff_policy_err(repo, lock, board_rel, mods, changed, "HEAD")):
        return err
    return _ci_history_err(repo, base, lock) if ci else None


def verify_repo(
    repo: Path,
    git_hook: bool = False,
    ci: bool = False,
    base: str | None = None,
    extra_check_cmd: str = "",
) -> tuple[bool, str]:
    """Execute the full fail-closed verification gate. Returns (ok, message)."""
    ref = "" if git_hook else ("HEAD" if ci else None)
    if not _has_blackboard(repo, ref, git_hook, ci):
        return True, "No blackboard lock initialized in this repository."
    lock = _load_json_dict(read_blob(repo, LOCK_REL, ref))
    if not lock:
        return False, "Blackboard lock was enabled but blackboard/.lock.json is missing or corrupt."
    board_rel = _board_rel(lock, repo)
    mods = lock.get("modules") or {}
    changed = staged_changed_files(repo) if git_hook else []
    if pre_err := _pre_verify_err(repo, lock, board_rel, mods, changed, git_hook, ci, base, ref):
        return False, pre_err
    targets = _target_modules(repo, lock, mods, changed, git_hook, ref)
    if terr := _verify_targets(repo, targets, mods, board_rel, lock.get("allowed_paths"), ref, ci, extra_check_cmd):
        return False, terr
    return True, f"Blackboard Lock PASSED ({len(targets)} module(s) verified)."


def get_repo_status(repo: Path) -> dict[str, Any]:
    """Return structured status summary of blackboard lock and modules."""
    lock = _load_json_dict(read_blob(repo, LOCK_REL, None))
    if not lock:
        return {"initialized": False, "repo": str(repo)}
    board_rel = _board_rel(lock, repo)
    mods = lock.get("modules") or {}
    ok, msg = verify_repo(repo, git_hook=False, ci=False)
    return {
        "initialized": True,
        "repo": str(repo),
        "board_file": board_rel,
        "integration_unlocked": bool(lock.get("integration_unlocked")),
        "modules": sorted(mods.keys()),
        "verified": ok,
        "message": msg,
    }
