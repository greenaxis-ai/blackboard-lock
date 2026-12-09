"""End-to-end, bilingual, counterexample, security, MCP, and release-gate tests for blackboard-lock."""

from __future__ import annotations

import io
import json
import re
import socket
import subprocess
from pathlib import Path

import pytest

from blackboard_lock import (
    BLOCK_EXIT,
    __version__,
    build_blind_pack,
    check_module,
    freeze_specs,
    init_repo,
    verify_repo,
)
from blackboard_lock.cli import main as cli_main
from blackboard_lock.git_utils import compute_code_tree_sha, sha256_text_bytes
from blackboard_lock.gov import validate_check_cmd
from blackboard_lock.mcp_server import _read_message, _write_message, handle_rpc_request

REPO_ROOT = Path(__file__).resolve().parents[1]


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test Bot")
    _git(repo, "config", "user.email", "test@example.com")
    # Isolate temp test repos from any machine-level global git hooks
    _git(repo, "config", "core.hooksPath", str(repo / ".git" / "hooks"))


def _write_clean_en_repo(repo: Path) -> str:
    """Create a complete frozen EN git repo with M01 spec, code, passing test, receipt, and audit."""
    _init_git_repo(repo)
    init_repo(repo, lang="en", with_ci=True, with_hook=False)

    (repo / "BLACKBOARD.md").write_text(
        "# BLACKBOARD\n- Project: Demo Billing\n- Goal: Deterministic fee calculation.\n",
        encoding="utf-8",
    )
    (repo / "blackboard" / "M01_spec.md").write_text(
        "# M01 Spec\n1. R1: Return sum of two positive integers.\n2. R2: Reject negative numbers with ValueError.\n",
        encoding="utf-8",
    )
    lock_path = repo / "blackboard" / ".lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["modules"]["M01"]["check_cmd"] = "python3 -m unittest tests/m01/test_calc.py"
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")

    freeze_specs(repo)
    _git(repo, "add", "BLACKBOARD.md", "blackboard/", ".github/")
    _git(repo, "commit", "-m", "docs: freeze M01 spec")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "src" / "m01" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "m01" / "calc.py").write_text(
        "def add_pos(a: int, b: int) -> int:\n"
        "    if a < 0 or b < 0:\n"
        "        raise ValueError('negative')\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    (repo / "tests" / "m01" / "test_calc.py").write_text(
        "import unittest\n"
        "from m01.calc import add_pos\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(add_pos(2, 3), 5)\n"
        "    def test_neg(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            add_pos(-1, 2)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src/m01", "tests/m01")
    rec = check_module(repo, "M01")
    pack = build_blind_pack(repo, "M01")
    assert "Spec Intentionally Hidden" in pack
    assert "R1: Return sum" not in pack
    assert rec["code_tree_sha256"] in pack

    spec_sha = sha256_text_bytes((repo / "blackboard" / "M01_spec.md").read_bytes())
    (repo / "blackboard" / "M01_reconcile.md").write_text(
        f"# M01 Blind Audit\n"
        f"- Spec SHA-256: {spec_sha}\n"
        f"- Code Tree SHA-256: {rec['code_tree_sha256']}\n"
        f"- Independent Reviewer Session: clean-window-01\n"
        f"- Verdict: PASS\n\n"
        f"## 1. Plain-Language Behavior Reverse-Translated from Code Only\n"
        f"Adds two non-negative integers and raises ValueError if either argument is negative.\n\n"
        f"## 2. Line-by-Line Reconciliation Against Locked Spec\n"
        f"| Rule ID | Actual Code Behavior | Status |\n"
        f"| :--- | :--- | :--- |\n"
        f"| R1 | Adds a and b when non-negative | PASS |\n"
        f"| R2 | Raises ValueError on negative inputs | PASS |\n",
        encoding="utf-8",
    )
    _git(repo, "add", "blackboard/M01_reconcile.md", "blackboard/.receipts/M01_check.json")
    return base_sha


def test_e2e_en_workflow_git_hook_and_ci(tmp_path: Path) -> None:
    repo = tmp_path / "en_repo"
    repo.mkdir()
    base_sha = _write_clean_en_repo(repo)

    ok, msg = verify_repo(repo, git_hook=True)
    assert ok, msg
    _git(repo, "commit", "-m", "feat(m01): implement add_pos")

    ok_ci, msg_ci = verify_repo(repo, ci=True, base=base_sha)
    assert ok_ci, msg_ci

    # Also verify pre-commit hook installation creates an executable fail-closed hook
    assert cli_main(["install-hook", str(repo)]) == 0
    hook_file = repo / ".git" / "hooks" / "pre-commit"
    assert hook_file.is_file() and "bb-lock verify . --git-hook" in hook_file.read_text(encoding="utf-8")


def test_e2e_zh_bilingual_workflow(tmp_path: Path) -> None:
    repo = tmp_path / "zh_repo"
    repo.mkdir()
    _init_git_repo(repo)
    assert cli_main(["init", str(repo), "--lang", "zh"]) == 0

    (repo / "00_总黑板.md").write_text("# 00_总黑板\n- 项目：测试项目\n- 目标：校验中文工作流。\n", encoding="utf-8")
    spec_path = repo / "blackboard" / "M01_示例模块_白话正本.md"
    spec_path.write_text("# M01 白话正本\n1. R1：输入正整数返回两倍值。\n", encoding="utf-8")
    lock_path = repo / "blackboard" / ".lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["modules"]["M01"]["check_cmd"] = "python3 -m unittest tests/m01/test_m.py"
    lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    assert cli_main(["freeze", str(repo)]) == 0
    _git(repo, "add", "00_总黑板.md", "blackboard/")
    _git(repo, "commit", "-m", "docs: 冻结中文正本")

    (repo / "src" / "m01" / "m.py").write_text("def dbl(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
    (repo / "tests" / "m01" / "test_m.py").write_text(
        "import unittest\nfrom m01.m import dbl\nclass T(unittest.TestCase):\n    def test_d(self):\n        self.assertEqual(dbl(3), 6)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src/m01", "tests/m01")
    assert cli_main(["check-module", str(repo), "--module", "M01"]) == 0
    code_sha = compute_code_tree_sha(repo, ["src/m01", "tests/m01"], "")
    spec_sha = sha256_text_bytes(spec_path.read_bytes())

    (repo / "blackboard" / "M01_反编译白话对账单.md").write_text(
        f"# M01_反编译白话对账单\n"
        f"- 对应白话正本指纹: {spec_sha}\n"
        f"- 对应模块代码指纹: {code_sha}\n"
        f"- 反编译独立窗口标识: clean-zh-01\n"
        f"- 逐条对账结论: PASS\n\n"
        f"## 一、只看代码反编译出的白话实际行为\n读取整数并返回两倍值。\n\n"
        f"## 二、与锁死白话正本逐条对账表\n"
        f"| 正本编号 | 实际行为 | 结果 (PASS / 通过) |\n| :--- | :--- | :--- |\n"
        f"| R1 | 返回输入值乘 2 | 通过 |\n",
        encoding="utf-8",
    )
    _git(repo, "add", "blackboard/M01_反编译白话对账单.md", "blackboard/.receipts/M01_check.json")
    assert cli_main(["verify", str(repo), "--git-hook"]) == 0


def test_counterexample_1_anti_self_grading_blocks_spec_and_cfg_edit(tmp_path: Path) -> None:
    repo = tmp_path / "ce1"
    repo.mkdir()
    _write_clean_en_repo(repo)

    # AI tries to quietly tweak the spec alongside code
    (repo / "blackboard" / "M01_spec.md").write_text(
        "# M01 Spec\n1. R1: Relaxed rule.\n2. R2: Ignore negatives.\n",
        encoding="utf-8",
    )
    _git(repo, "add", "blackboard/M01_spec.md")
    rc = cli_main(["verify", str(repo), "--git-hook"])
    assert rc == BLOCK_EXIT


def test_counterexample_2_stealth_edit_and_stray_file_blocked(tmp_path: Path) -> None:
    repo = tmp_path / "ce2"
    repo.mkdir()
    _write_clean_en_repo(repo)

    # Sneak 1 comment line into src/m01 after check-module & audit passed
    calc = repo / "src" / "m01" / "calc.py"
    calc.write_text(calc.read_text(encoding="utf-8") + "# stealth line\n", encoding="utf-8")
    _git(repo, "add", "src/m01/calc.py")
    ok, msg = verify_repo(repo, git_hook=True)
    assert not ok and "stale" in msg.lower()

    # Drop unmanaged stray file
    (repo / "evil.py").write_text("print('bypass')\n", encoding="utf-8")
    _git(repo, "add", "evil.py")
    ok2, msg2 = verify_repo(repo, git_hook=True)
    assert not ok2 and "evil.py" in msg2


def test_counterexample_3_cross_module_and_missing_reconcile_row_blocked(tmp_path: Path) -> None:
    repo = tmp_path / "ce3"
    repo.mkdir()
    _write_clean_en_repo(repo)
    _git(repo, "commit", "-m", "feat(m01): initial")

    # Add second module M02 cleanly via spec freeze
    (repo / "src" / "m02").mkdir(parents=True)
    (repo / "tests" / "m02").mkdir(parents=True)
    (repo / "blackboard" / "M02_spec.md").write_text("# M02\n1. R1: Auth check.\n", encoding="utf-8")
    freeze_specs(repo)
    lock_path = repo / "blackboard" / ".lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["modules"]["M02"]["check_cmd"] = "python3 -m unittest tests/m02/test_auth.py"
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    freeze_specs(repo)
    _git(repo, "add", "blackboard/")
    _git(repo, "commit", "-m", "docs: add M02 spec")

    # Cross-module commit without integration_unlocked -> blocked
    (repo / "src" / "m01" / "calc.py").write_text("def add_pos(a, b): return a + b\n", encoding="utf-8")
    (repo / "src" / "m02" / "auth.py").write_text("def ok(): return True\n", encoding="utf-8")
    _git(repo, "add", "src/m01/calc.py", "src/m02/auth.py")
    ok_cross, msg_cross = verify_repo(repo, git_hook=True)
    assert not ok_cross and "multiple modules" in msg_cross.lower()

    # Missing R2 row in reconcile sheet -> blocked
    _git(repo, "reset", "--hard", "HEAD")
    bad_rec = repo / "blackboard" / "M01_reconcile.md"
    bad_rec.write_text(
        bad_rec.read_text(encoding="utf-8").replace("| R2 | Raises ValueError on negative inputs | PASS |", ""),
        encoding="utf-8",
    )
    ok_row, msg_row = verify_repo(repo, git_hook=False)
    assert not ok_row and "R2" in msg_row


def test_counterexample_4_ci_catches_integration_toggle_cheat(tmp_path: Path) -> None:
    repo = tmp_path / "ce4"
    repo.mkdir()
    base_sha = _write_clean_en_repo(repo)
    _git(repo, "commit", "-m", "feat(m01): good commit")

    # Toggle integration_unlocked ON in commit 2, then OFF in commit 3
    lock_path = repo / "blackboard" / ".lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["integration_unlocked"] = True
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    freeze_specs(repo)
    _git(repo, "add", "blackboard/.lock.json")
    _git(repo, "commit", "-m", "chore: toggle on")

    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["integration_unlocked"] = False
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    freeze_specs(repo)
    _git(repo, "add", "blackboard/.lock.json")
    _git(repo, "commit", "-m", "chore: toggle off")

    ok_ci, msg_ci = verify_repo(repo, ci=True, base=base_sha)
    assert not ok_ci and "integration_unlocked" in msg_ci


def test_mcp_roundtrip_sandboxing_and_malformed_frames(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = tmp_path / "mcp_repo"
    repo.mkdir()
    _write_clean_en_repo(repo)

    # Without BB_LOCK_WORKSPACE_ROOT, repo outside CWD is blocked
    monkeypatch.delenv("BB_LOCK_WORKSPACE_ROOT", raising=False)
    blocked_cwd = handle_rpc_request(
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "bb_status", "arguments": {"repo_dir": str(repo)}}}
    )
    assert blocked_cwd is not None and blocked_cwd["result"].get("isError") is True

    monkeypatch.setenv("BB_LOCK_WORKSPACE_ROOT", str(tmp_path))
    init_resp = handle_rpc_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}
    )
    assert init_resp is not None and init_resp["result"]["protocolVersion"] == "2024-11-05"
    assert init_resp["result"]["serverInfo"]["version"] == __version__

    ver_resp = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "bb_verify", "arguments": {"repo_dir": str(repo), "git_hook": True}},
        }
    )
    assert ver_resp is not None and json.loads(ver_resp["result"]["content"][0]["text"])["passed"] is True

    # Traversal attempt rejected
    bad_resp = handle_rpc_request(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bb_status", "arguments": {"repo_dir": f"{repo}/../etc"}}}
    )
    assert bad_resp is not None and bad_resp["result"].get("isError") is True


def test_mcp_malformed_and_oversized_content_length_safe() -> None:
    buf = io.BytesIO()
    _write_message(buf, {"jsonrpc": "2.0", "id": 9, "method": "ping"}, "framed")
    buf.seek(0)
    msg, mode = _read_message(buf)
    assert mode == "framed" and msg is not None and msg["id"] == 9

    bad_int, mode_int = _read_message(io.BytesIO(b"Content-Length: abc\r\n\r\n{}"))
    assert bad_int is None and mode_int == "skip"

    huge, mode_huge = _read_message(io.BytesIO(b"Content-Length: 2000000000\r\n\r\n"))
    assert huge is None and mode_huge == "skip"


def test_opus_p0_evil_merge_blocked_in_ci(tmp_path: Path) -> None:
    repo = tmp_path / "merge_repo"
    repo.mkdir()
    base_sha = _write_clean_en_repo(repo)
    _git(repo, "commit", "-m", "feat(m01): base m01")

    # Branch A updates docs/a.md; Branch B updates docs/b.md; merge commit secretly tampers with spec + code
    _git(repo, "checkout", "-b", "branch-a")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    _git(repo, "add", "docs/a.md")
    _git(repo, "commit", "-m", "docs: add a")

    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "branch-b")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "b.md").write_text("# B\n", encoding="utf-8")
    _git(repo, "add", "docs/b.md")
    _git(repo, "commit", "-m", "docs: add b")

    _git(repo, "merge", "--no-commit", "--no-ff", "branch-a")
    # Evil merge: sneak edits into both code and spec + re-freeze lockfile inside the merge commit
    (repo / "src" / "m01" / "calc.py").write_text("def add_pos(a, b): return a + b\n", encoding="utf-8")
    (repo / "blackboard" / "M01_spec.md").write_text("# M01 Spec\n1. R1: Tampered.\n", encoding="utf-8")
    freeze_specs(repo)
    _git(repo, "add", "src/m01/calc.py", "blackboard/M01_spec.md", "blackboard/.lock.json")
    _git(repo, "commit", "-m", "merge: evil edit")

    ok, msg = verify_repo(repo, ci=True, base=base_sha)
    assert not ok and "anti-self-grading" in msg.lower()


def test_opus_p0_extra_check_cmd_blocks_shells_and_isolates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = tmp_path / "extra_repo"
    repo.mkdir()
    _write_clean_en_repo(repo)

    with pytest.raises(RuntimeError, match="raw shell interpreter"):
        check_module(repo, "M01", extra_check_cmd="bash -c 'echo pwn'")

    monkeypatch.setenv("LD_PRELOAD", str(tmp_path / "fake.so"))
    rec = check_module(repo, "M01", extra_check_cmd="python3 -m unittest tests/m01/test_calc.py")
    assert rec["exit_code"] == 0


def test_opus_p1_runner_windows_exe_path_injection_and_go_node() -> None:
    assert validate_check_cmd("python.exe -m unittest tests/m01/test_a.py", ["src/m01", "tests/m01"])[0] is not None
    assert validate_check_cmd("pytest.exe -q tests/m01", ["src/m01", "tests/m01"])[0] is not None
    assert validate_check_cmd("/opt/evil/python3 -m unittest tests/m01/test_a.py", ["src/m01", "tests/m01"])[0] is None
    assert validate_check_cmd("go test -v -count=1 -timeout=30s src/m01/...", ["src/m01"])[0] is not None
    assert validate_check_cmd("node --test tests/m01", ["src/m01", "tests/m01"])[0] is not None


def test_opus_p1_allowed_paths_pytest_cfg_root_commit_and_symlink(tmp_path: Path) -> None:
    repo = tmp_path / "existing_repo"
    repo.mkdir()
    _init_git_repo(repo)
    init_repo(repo, lang="en", with_ci=True, with_hook=False)

    # Standard pyproject.toml with testpaths + pythonpath must NOT be false-blocked
    (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["src"]\n', encoding="utf-8")
    (repo / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
    (repo / "BLACKBOARD.md").write_text("# BLACKBOARD\n- Goal: Existing repo onboarding.\n", encoding="utf-8")
    (repo / "blackboard" / "M01_spec.md").write_text("# M01\n1. R1: Return 1.\n", encoding="utf-8")
    lock_path = repo / "blackboard" / ".lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["allowed_paths"] = [".github/workflows/*.yml", "Makefile"]
    lock["modules"]["M01"]["check_cmd"] = "python3 -m unittest tests/m01/test_one.py"
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    freeze_specs(repo)

    # Root commit (no HEAD yet) with board + Makefile + pyproject.toml passes git_hook cleanly
    _git(repo, "add", "-A")
    ok_root, msg_root = verify_repo(repo, git_hook=True)
    assert ok_root, msg_root

    # Escaping symlink inside repo is blocked (skip symlink creation on unprivileged Windows)
    escape = tmp_path / "outside.txt"
    escape.write_text("secret", encoding="utf-8")
    try:
        (repo / "src" / "m01" / "leak.txt").symlink_to(escape)
    except OSError:
        return
    ok_sym, msg_sym = verify_repo(repo, git_hook=False)
    assert not ok_sym and "symlink" in msg_sym.lower()


def test_zero_network_no_socket_guarantee(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _blocked(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Network access is forbidden in blackboard-lock")

    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket.socket, "connect", _blocked)

    repo = tmp_path / "offline_repo"
    repo.mkdir()
    _write_clean_en_repo(repo)
    ok, msg = verify_repo(repo, git_hook=True)
    assert ok, msg


def test_version_single_source_of_truth() -> None:
    pyproject_txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_txt, flags=re.MULTILINE)
    assert m is not None and m.group(1) == __version__
    assert "setuptools>=77.0.3" in pyproject_txt

    server_json = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
    plugin_json = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    market_json = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert [
        server_json["version"],
        server_json["packages"][0]["version"],
        plugin_json["version"],
        market_json["metadata"]["version"],
    ] == [__version__] * 4
    assert server_json["packages"][0]["packageArguments"][0]["value"] == "mcp"


def test_skill_sync_and_apache_license() -> None:
    root_skill = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
    pkg_skill = (REPO_ROOT / "src" / "blackboard_lock" / "data" / "SKILL.md").read_text(encoding="utf-8")
    plugin_skill = (REPO_ROOT / "skills" / "blackboard-lock" / "SKILL.md").read_text(encoding="utf-8")
    assert f'version: "{__version__}"' in root_skill
    assert root_skill == pkg_skill == plugin_skill
    assert (REPO_ROOT / ".mcp.json").is_file()

    license_txt = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "9. Accepting Warranty or Additional Liability." in license_txt
    assert "APPENDIX: How to apply the Apache License to your work." in license_txt
    assert (REPO_ROOT / "NOTICE").is_file()


def test_zero_internal_leaks_and_pure_english_svgs() -> None:
    forbidden = re.compile(
        r"ga2-data|ga_bb_prim_adapter|microos_bridge|prim-audit|paperclip|jinxin|金鑫|罗兰|rolen|元引擎|轴芯|太湖链|spark-a|绿马仕|一体设计师|POCKET\.md",
        re.IGNORECASE,
    )
    scan_paths = [
        REPO_ROOT / rel for rel in ("README.md", "README.zh-CN.md", "SKILL.md", "action.yml", "pyproject.toml")
    ] + list((REPO_ROOT / "src").rglob("*.py"))
    for path in scan_paths:
        assert not forbidden.search(path.read_text(encoding="utf-8")), f"Internal leak found in {path}"

    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    for svg_name in ("hero-drift-blocked.svg", "workflow-blind-audit.svg"):
        svg_txt = (REPO_ROOT / "assets" / svg_name).read_text(encoding="utf-8")
        assert not cjk_re.search(svg_txt), f"Unexpected CJK in assets/{svg_name}"


def test_cursor_plugin_manifest_schema() -> None:
    plugin_keys = {
        "name",
        "displayName",
        "description",
        "version",
        "minClientVersions",
        "author",
        "publisher",
        "homepage",
        "repository",
        "license",
        "logo",
        "keywords",
        "category",
        "tags",
        "commands",
        "agents",
        "skills",
        "rules",
        "hooks",
        "variables",
        "mcpServers",
    }
    market_keys = {"name", "owner", "metadata", "plugins"}
    plugin = json.loads((REPO_ROOT / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8"))
    market = json.loads((REPO_ROOT / ".cursor-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert set(plugin) <= plugin_keys and set(plugin["author"]) <= {"name", "email"}
    assert plugin["name"] == "blackboard-lock" and plugin["version"] == __version__
    assert plugin["skills"] == "./skills/" and plugin["mcpServers"] == "./.mcp.json"
    assert set(market) <= market_keys and set(market["owner"]) <= {"name", "email"}
    assert len(market["plugins"]) == 1
    entry = market["plugins"][0]
    assert set(entry) <= {"name", "source", "description"} and entry["source"] == "."
