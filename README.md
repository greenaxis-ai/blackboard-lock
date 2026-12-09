<!-- mcp-name: io.github.greenaxis-ai/blackboard-lock -->

# `blackboard-lock` (`bb-lock`) — Don't Trust AI Agents to Grade Their Own Homework

**[English](./README.md) | [简体中文](./README.zh-CN.md)**

[![CI](https://github.com/greenaxis-ai/blackboard-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/greenaxis-ai/blackboard-lock/actions/workflows/ci.yml) ![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(Python%20stdlib)-brightgreen) ![Zero LLM Calls](https://img.shields.io/badge/LLM%20calls-0%20(100%25%20deterministic)-10b981) ![License](https://img.shields.io/badge/license-Apache--2.0-blue) ![MCP + Action](https://img.shields.io/badge/MCP%20%2B%20Git%20Hook%20%2B%20Action-ready-0ea5e9)

> **Spec-driven prompts are polite suggestions. `blackboard-lock` is a cryptographic Git/CI hard gate.**
>
> Built for **non-coding founders, PMs, and engineering leads** governing AI coding agents (Claude Code, Cursor, Codex, Gemini CLI). It enforces plain-language specifications with **zero LLM calls, zero third-party dependencies, and zero network access** (proven by a `no-socket` test in CI).

![AI Agent Drift Blocked by blackboard-lock](./assets/hero-drift-blocked.svg)

---

## Why Existing Spec Tools Still Let Agents Cheat

| Capability | Prompt / Spec Kits (`spec-kit`, `openspec`) | Doc-Code Sync (`drift`) | **`blackboard-lock` (`bb-lock`)** |
| :--- | :---: | :---: | :---: |
| Plain-language spec with `R1..Rn` rules | Yes | Partial | **Yes (English + `--lang zh`)** |
| **Blocks editing specs / root configs / CI in a code commit** *(Anti-Self-Grading)* | No | No | **Hard Exit 10** |
| **Blind Reverse-Translation Audit** *(spec physically hidden from reviewer)* | No | No | **Built-in (`blind-pack`)** |
| **Staged-Blob `code_tree_sha256` Binding** *(1 stealth line invalidates audit)* | No | AST only | **SHA-256 Hard Lock** |
| **Single-Commit Single-Module Isolation** | No | No | **Hard Exit 10** |
| **Zero-Dep & Zero-Network (`no-socket` tested)** | No | No | **Yes (Python stdlib)** |

![4-Step Blind Reverse-Translation Workflow](./assets/workflow-blind-audit.svg)

---

## Quickstart in 30 Seconds

```bash
# Run directly without polluting global Python:
uvx blackboard-lock init . --with-ci --with-hook

# Or install via pip:
pip install blackboard-lock

# For Chinese plain-language templates (00_总黑板.md):
bb-lock init . --lang zh --with-ci --with-hook
```

### The 4-Command Governance Loop

```bash
# 1. Human writes BLACKBOARD.md and blackboard/M01_spec.md (with R1, R2, R3...), then freezes:
bb-lock freeze .
git add BLACKBOARD.md blackboard/ && git commit -m "docs: freeze M01 plain-language spec"

# 2. Coding agent writes code inside src/m01 & tests/m01, stages files, and runs isolated tests:
git add src/m01 tests/m01
bb-lock check-module . --module M01

# 3. Export a spec-hidden bundle for a clean/different AI session to reverse-translate into plain language:
bb-lock blind-pack . --module M01 > /tmp/m01_blind.md
# Reviewer fills blackboard/M01_reconcile.md (Section 1 plain behavior + Section 2 R1..Rn PASS table)

# 4. Stage receipt + audit sheet and commit — pre-commit hook & CI verify everything:
git add blackboard/M01_reconcile.md blackboard/.receipts/M01_check.json
git commit -m "feat(m01): implement M01 per locked spec"
```

If the coding agent **edits `M01_spec.md`**, **touches `src/m02`**, **drops an unmanaged `tests/conftest.py`**, or **sneaks in 1 extra line after audit**, `bb-lock verify --git-hook` exits with **`10`** and blocks the commit immediately.

---

## GitHub Action & MCP Server

### 1. Drop-In GitHub Action (`.github/workflows/blackboard-gate.yml`)
```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0

- uses: greenaxis-ai/blackboard-lock@v0.1.0
  with:
    repo_dir: "."
    ci: "true"
    python_packages: "pytest"   # or "-e ." for your project's own test dependencies
    base: ${{ github.event.pull_request.base.sha || github.event.before }}
```
*(Fails closed with `Exit 10` if `blackboard/.lock.json` is missing—for example if `actions/checkout` was omitted. For existing repos with extra root/workflow files, list safe relative globs under `"allowed_paths"` in `blackboard/.lock.json` and run `bb-lock freeze .`.)*

### 2. Zero-Dep Stdio MCP Server (Claude Code / Cursor / Codex)
```json
{
  "mcpServers": {
    "blackboard-lock": {
      "command": "uvx",
      "args": ["--from", "blackboard-lock", "bb-lock-mcp"]
    }
  }
}
```
Exposes 4 sandboxed tools: `bb_status`, `bb_freeze`, `bb_blind_pack`, `bb_verify`. Paths are confined to `BB_LOCK_WORKSPACE_ROOT` (or the current working directory when unset). Bundled `.cursor-plugin/`, `.claude-plugin/`, `.mcp.json`, and `skills/blackboard-lock/SKILL.md` enable one-click discovery in Cursor and Claude Code.

### 3. Extensible Custom Gate Hook
Plug in your own linter, formal verifier, or internal policy engine via `--extra-check-cmd` (executed inside an isolated temporary copy with sanitized environment variables; raw shell interpreters like `bash`/`sh` are blocked):
```bash
bb-lock check-module . --module M01 --extra-check-cmd "ruff check src/m01"
```

---

## Limitations & Threat Model

- **Deterministic Structural & Cryptographic Gate, Not an AI Judge**: `bb-lock` guarantees *process integrity* (anti-self-grading, module isolation, root-config safety, staged SHA-256 binding, full `R1..Rn` reconciliation, and PR commit-history integrity including evil-merge detection). It does not replace human judgment on whether the blind reviewer's plain-language summary matches your business intent—it makes the audit impossible to skip, and any post-audit code edit is cryptographically detectable.
- **Isolated Check Execution**: `check-module`, `verify --ci`, and `--extra-check-cmd` execute in a clean temporary copy of the repo with sanitized environment variables (`PYTHONPATH` pinned to temp repo, `PYTEST_ADDOPTS`/`NODE_OPTIONS`/`LD_PRELOAD` stripped), bare-runner allowlists, and symlink-escape blocking. For untrusted third-party code, run CI inside ephemeral containers (e.g., GitHub Actions `ubuntu-latest`).
- **100% Zero-Network Guarantee**: Verified in CI (`test_zero_network_no_socket_guarantee`) with Python `socket` disabled. Nothing leaves your machine.

---

## License, Trademark & Ecosystem

Open-sourced under [**Apache-2.0**](./LICENSE) (see [**NOTICE**](./NOTICE) for trademark boundaries under Section 6, and [**CLA.md**](./CLA.md)) by **Green Axis (Wuxi) Technology Co., Ltd.** (`绿轴（无锡）科技有限公司`) as part of the **PoHA (`Proof of Human-Accountable Action`)** open developer ecosystem alongside [**`ga-energy-label`**](https://github.com/greenaxis-ai/ga-energy-label).
