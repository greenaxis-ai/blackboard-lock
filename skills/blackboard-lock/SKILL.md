---
name: blackboard-lock
description: Zero-LLM plain-language spec lock and blind reverse-translation audit gate (`bb-lock`) that stops AI coding agents from editing specs to pass tests or drifting across modules.
metadata:
  version: "0.1.0"
---

# Blackboard Lock (`blackboard-lock` v0.1.0)

Use this skill whenever the user wants to govern AI coding agents with a plain-language specification lock, prevent agent self-grading, or run a blind reverse-translation audit before committing code.

## Core Rules (Fail-Closed)
1. **Never edit specs, `BLACKBOARD.md`, `.lock.json`, root configs, or CI workflows in the same commit as module code.**
2. **One commit = one module** unless the human explicitly unlocks `integration_unlocked` after every module has code.
3. **Blind Reverse-Translation Audit**:
   - Run `bb-lock blind-pack . --module M01` to export source/tests **without** the spec.
   - Ask a clean, independent session (ideally a different model family) to explain in plain language what the code actually does, how it handles errors, and whether any hidden branch exists.
   - Fill `blackboard/M01_reconcile.md` (with exact `Spec SHA-256`, `Code Tree SHA-256`, reviewer session ID, `Verdict: PASS`, and `PASS` on every `R1..Rn` row).
4. **Verify before commit**:
   ```bash
   bb-lock check-module . --module M01
   git add src/m01 tests/m01 blackboard/M01_reconcile.md blackboard/.receipts/M01_check.json
   bb-lock verify . --git-hook
   ```

## MCP Tools Available
- `bb_status` — inspect lock state and current verification verdict
- `bb_freeze` — freeze `BLACKBOARD.md`, module `R1..Rn` specs, and governance hash
- `bb_blind_pack` — bundle module source/tests only (spec hidden) for blind audit
- `bb_verify` — run the full Exit 10 verification gate locally or in CI mode
