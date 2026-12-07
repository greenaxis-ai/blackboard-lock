# Contributing to `blackboard-lock`

We welcome bug fixes, cross-platform test runners, and stricter deterministic counterexample tests!

## Development Setup
```bash
git clone https://github.com/greenaxis-ai/blackboard-lock.git
cd blackboard-lock
pip install -e . pytest ruff
ruff check src tests
pytest -v
```

## Contribution Rules
1. **Zero external runtime dependencies**: Keep `dependencies = []` (Python `>=3.10` stdlib only).
2. **Fail-closed by default**: Any bypass or new check must include a negative counterexample test proving `Exit 10`.
3. **Zero network calls**: Every PR must pass `test_zero_network_no_socket_guarantee`.
4. **English-first public UX**: Keep English output, docs, and English SVG assets free of stray non-English text; optional `--lang zh` templates live in `templates.py`.
