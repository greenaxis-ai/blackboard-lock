"""Bilingual repository scaffold templates (English default, optional --lang zh) and CI/hook assets."""

from __future__ import annotations

from typing import Any

LOCK_REL = "blackboard/.lock.json"
BOARD_EN = "BLACKBOARD.md"
BOARD_ZH = "00_总黑板.md"

EN_BOARD_TPL = """# BLACKBOARD — Project Plain-Language Source of Truth

- **Project Name**: TODO_LOCK (replace with your project name)
- **One-Line Goal**: TODO_LOCK (describe what this repository does in plain language)
- **Universal Fail-Safe Rules**: Never corrupt source files, never commit half-finished work, fail closed on missing config, keep re-runs idempotent.
- **Isolated Modules (Single-Responsibility Boundaries)**:
  - `M01` (Example Module): Owns `src/m01` and `tests/m01`; passes verified facts downstream without mutating upstream state.
"""

EN_SPEC_TPL = """# M01 Plain-Language Specification

1. R1 (Core Behavior): Describe what this module must do for normal inputs.
2. R2 (Boundary & Failure): Describe how invalid inputs or failures must be blocked cleanly.
3. R3 (Explicit Non-Goal): Describe what this module must never touch or do.
TODO_LOCK
"""

EN_RECONCILE_TPL = """# M01 Blind Reverse-Translation Audit

- Spec SHA-256: TODO_DECOMPILE
- Code Tree SHA-256: TODO_DECOMPILE
- Independent Reviewer Session: TODO_DECOMPILE
- Verdict: FAIL

## 1. Plain-Language Behavior Reverse-Translated from Code Only

Describe what the code actually does without reading the spec first.

## 2. Line-by-Line Reconciliation Against Locked Spec

| Rule ID | Actual Code Behavior | Status |
| :--- | :--- | :--- |
| R1 | TODO_DECOMPILE | MISSING |
| R2 | TODO_DECOMPILE | MISSING |
| R3 | TODO_DECOMPILE | MISSING |
"""

ZH_BOARD_TPL = """# 00_总黑板（全项目唯一白话总地图 · 受控升版）

- **项目名称**：请填写
- **总目标一句话**：请填写
- **通用机器兜底**：断网/满盘/超时不伤原件、不交半截、停下报警、修好重来不重复。
- **独立模块与单线传递**：
  - `M01`（示例模块）：负责 `src/m01` 与 `tests/m01`，只传已确认事实给下游，绝不回头改上游账。
"""

ZH_SPEC_TPL = """# M01_示例模块_白话正本

1. R1（这次做）：请填写正常输入下的核心行为。
2. R2（边界异常）：请填写异常输入或故障时如何拦截兜底。
3. R3（明确不做）：请填写本模块严禁触碰的边界。
TODO_LOCK
"""

ZH_RECONCILE_TPL = """# M01_反编译白话对账单

- 对应白话正本指纹: TODO_DECOMPILE
- 对应模块代码指纹: TODO_DECOMPILE
- 反编译独立窗口标识: TODO_DECOMPILE
- 逐条对账结论: FAIL

## 一、只看代码反编译出的白话实际行为

仅根据代码写出实际做了什么、遇异常怎么拦、有没有多写暗岔路。

## 二、与锁死白话正本逐条对账表

| 正本编号 | 实际行为 | 结果 (PASS / 通过) |
| :--- | :--- | :--- |
| R1 | TODO_DECOMPILE | 【漏写】 |
| R2 | TODO_DECOMPILE | 【漏写】 |
| R3 | TODO_DECOMPILE | 【漏写】 |
"""

CI_WORKFLOW_YML = """name: Blackboard Lock Gate

on:
  push:
  pull_request:

jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install blackboard-lock and test runner
        run: |
          pip install --no-cache-dir blackboard-lock pytest
          # Install your project's own dependencies here if needed (e.g., pip install -e .)

      - name: Verify Blackboard Lock & Commit History
        env:
          PR_BASE: ${{ github.event.pull_request.base.sha }}
          PUSH_BEFORE: ${{ github.event.before }}
        run: |
          BASE="${PR_BASE:-$PUSH_BEFORE}"
          if [ -n "$BASE" ] && [ "$BASE" != "0000000000000000000000000000000000000000" ]; then
            bb-lock verify . --ci --base "$BASE"
          else
            bb-lock verify . --ci
          fi
"""

PRE_COMMIT_HOOK_MARKER = "# >>> blackboard-lock pre-commit gate >>>"
PRE_COMMIT_HOOK_END = "# <<< blackboard-lock pre-commit gate <<<"
PRE_COMMIT_HOOK_SNIPPET = f"""{PRE_COMMIT_HOOK_MARKER}
if command -v bb-lock >/dev/null 2>&1; then
  bb-lock verify . --git-hook || exit $?
elif command -v uvx >/dev/null 2>&1; then
  uvx blackboard-lock verify . --git-hook || exit $?
else
  echo "[blackboard-lock] ERROR: bb-lock CLI not found in PATH (fail-closed)." >&2
  exit 10
fi
{PRE_COMMIT_HOOK_END}
"""


def build_codeowners(board_rel: str, root_cfg: tuple[str, ...], owner: str = "@repo-owner") -> str:
    """Generate CODEOWNERS protecting the blackboard, lockfile, CI gate, and root configs."""
    handle = owner.strip() or "@repo-owner"
    header = "# Replace @repo-owner with your real GitHub username or @org/team before enabling branch protection.\n"
    protected = (board_rel, "blackboard/", ".github/", *root_cfg)
    return header + "".join(f"/{path} {handle}\n" for path in protected)


def get_scaffold(lang: str = "en") -> tuple[str, dict[str, str], dict[str, dict[str, Any]]]:
    """Return (board_rel, template_files, initial_modules) for English or Chinese mode."""
    if lang == "zh":
        files = {
            BOARD_ZH: ZH_BOARD_TPL,
            "blackboard/M01_示例模块_白话正本.md": ZH_SPEC_TPL,
            "blackboard/M01_反编译白话对账单.md": ZH_RECONCILE_TPL,
        }
        modules = {
            "M01": {
                "name": "示例模块",
                "spec_file": "blackboard/M01_示例模块_白话正本.md",
                "spec_sha256": "",
                "decompile_file": "blackboard/M01_反编译白话对账单.md",
                "code_paths": ["src/m01", "tests/m01"],
                "check_cmd": "pytest -q tests/m01",
            }
        }
        return BOARD_ZH, files, modules

    files = {
        BOARD_EN: EN_BOARD_TPL,
        "blackboard/M01_spec.md": EN_SPEC_TPL,
        "blackboard/M01_reconcile.md": EN_RECONCILE_TPL,
    }
    modules = {
        "M01": {
            "name": "Example Module",
            "spec_file": "blackboard/M01_spec.md",
            "spec_sha256": "",
            "decompile_file": "blackboard/M01_reconcile.md",
            "code_paths": ["src/m01", "tests/m01"],
            "check_cmd": "pytest -q tests/m01",
        }
    }
    return BOARD_EN, files, modules
