# Changelog

All notable changes to `blackboard-lock` will be documented in this file.

## [0.1.0] - 2026-12-07

### Added
- Clean-room zero-dependency CLI (`bb-lock` / `blackboard-lock`) supporting `init`, `freeze`, `blind-pack`, `check-module`, `verify`, `install-hook`, `status`, and `mcp`.
- Anti-Self-Grading Lock blocking simultaneous edits to specs, `BLACKBOARD.md`, `.lock.json`, root configs, or CI gate files during code commits (`Exit 10`).
- Blind Reverse-Translation Audit (`blind-pack`) bundling module code with specs physically hidden, reconciled row-by-row against `R1..Rn` with staged `code_tree_sha256` binding.
- Single-commit single-module isolation, unmanaged stray-file blocker, isolated temp-copy test execution, and CI commit-history audit (`--ci --base`).
- Bilingual scaffold support (`--lang en` default, `--lang zh` Chinese templates).
- Zero-dep stdio MCP Server (`bb-lock-mcp`) with realpath traversal guard, GitHub Action (`action.yml`), and Agent Skill (`SKILL.md`).
