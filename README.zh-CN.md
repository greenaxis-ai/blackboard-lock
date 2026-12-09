# `blackboard-lock`（`bb-lock`）— 别让写代码的 AI 自己批改作业

**[简体中文](./README.zh-CN.md) | [English](./README.md)**

[![CI](https://github.com/greenaxis-ai/blackboard-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/greenaxis-ai/blackboard-lock/actions/workflows/ci.yml) ![零依赖](https://img.shields.io/badge/依赖-0%20(Python标准库)-brightgreen) ![零大模型](https://img.shields.io/badge/大模型调用-0%20(100%25确定性)-10b981) ![Apache-2.0](https://img.shields.io/badge/协议-Apache--2.0-blue)

> **给不读代码的决策者、架构师与工程团队：用一份锁死的白话总黑板 + 盲反编译对账 + Git/CI 硬门禁，从物理出口彻底锁死 AI 写码漂移。**
>
> **零第三方依赖、零大模型调用、100% 断网本地运行**（CI 内置禁网 `no-socket` 单测自证）。

![bb-lock 拦截 AI 漂移对比图](./assets/hero-drift-blocked.svg)

---

## 为什么现有 AI 规范工具依然拦不住漂移？

很多提示词框架（Spec Kit / OpenSpec）只负责把需求写成 Markdown，但 **AI 写代码时完全可以**：
1. 写着写着顺手把需求文档改成迎合自己写歪的代码；
2. 跨模块乱摸别人的目录，或者塞一个未登记的 `tests/conftest.py` 绕过测试；
3. 审完代码后又偷偷多改了两行，直接 `git commit` 蒙混过关。

**`bb-lock` 在 `git commit` 和 CI 出口焊死四把确定性铁锁（触发即返 `Exit 10` 硬拦）：**
1. **反自批锁**：只要这次提交改了模块代码，严禁同时修改总黑板、白话正本、`.lock.json`、根配置（`pyproject.toml`/`package.json`）或 CI 门禁文件；
2. **单提交单模块隔离**：未开启联调开关前，一次提交严禁跨越多个模块，且严禁在仓内放置未纳管的杂项脚本或越界软链接；
3. **盲反编译白话对账**：`bb-lock blind-pack` 打包源码时**物理屏蔽原需求正本**，逼另一个干净窗口的 AI“只看代码用大白话写清实际干了什么、遇异常怎么拦、有没有多余暗岔路”，再逐条核对 `R1..Rn` 写明 `PASS`；
4. **暂存区代码树 `SHA-256` 绑定 + CI 历史逐笔审查**：审核通过后多改一个字指纹立刻失效；PR 中途偷开联调开关又关掉，CI 逐笔追溯直接拦截。

![四步盲反编译治理闭环](./assets/workflow-blind-audit.svg)

---

## 30 秒上手（支持中文原生模板 `--lang zh`）

```bash
# 免污染全局环境直接运行（支持 Mac / Linux / Windows）：
uvx blackboard-lock init . --lang zh --with-ci --with-hook

# 或 pip 安装：
pip install blackboard-lock
```

### 四步闭环用法

```bash
# 1. 决策者写好 00_总黑板.md 与 blackboard/M01_示例模块_白话正本.md（带 R1/R2/R3 编号），锁死指纹：
bb-lock freeze .
git add 00_总黑板.md blackboard/ && git commit -m "docs: 冻结 M01 白话正本"

# 2. 写码 AI 在 src/m01 和 tests/m01 完工并暂存后，执行隔离测试并生成回执：
git add src/m01 tests/m01
bb-lock check-module . --module M01

# 3. 导出盲反编译源码包（已物理屏蔽原正本），丢给另一个独立窗口做白话反译并对账：
bb-lock blind-pack . --module M01 > /tmp/m01_blind.md
# 独立审核窗口填好 blackboard/M01_反编译白话对账单.md（逐条 PASS + 指纹一致）

# 4. 暂存回执与对账单并提交——Git pre-commit 钩子与 CI 自动验明放行：
git add blackboard/M01_反编译白话对账单.md blackboard/.receipts/M01_check.json
git commit -m "feat(m01): 按锁死正本完成 M01"
```

*(存量仓库接入时，若有额外的 `.github/workflows/*.yml`、`Makefile` 等文件，可在 `blackboard/.lock.json` 的 `allowed_paths` 中列出相对路径通配符并重跑 `bb-lock freeze .`，同样受治理指纹保护。)*

---

## GitHub Action 与零依赖 MCP 服务

### 1. 开箱即用 GitHub Action
```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0

- uses: greenaxis-ai/blackboard-lock@v0.1.0
  with:
    repo_dir: "."
    ci: "true"
    python_packages: "pytest"   # 按需填写你的测试依赖（如 "-e ."）
    base: ${{ github.event.pull_request.base.sha || github.event.before }}
```
*(若漏写 `actions/checkout` 导致找不到 `blackboard/.lock.json`，默认按 fail-closed 原则直接 `Exit 10` 拦停，绝不静默放绿灯。)*

### 2. 零依赖 Stdio MCP 服务（Claude Code / Cursor / Codex）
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
暴露 4 个受目录沙箱约束的工具：`bb_status`、`bb_freeze`、`bb_blind_pack`、`bb_verify`。默认锁定当前工作目录或环境变量 `BB_LOCK_WORKSPACE_ROOT`。仓库内已自带 `.cursor-plugin/`、`.claude-plugin/`、`.mcp.json` 与 `skills/blackboard-lock/SKILL.md` 插件清单，支持 Cursor 与 Claude Code 一键发现挂载。

### 3. 边界与威胁模型（诚实说明）
- **确定性流程与密码学门禁，不替代人类判断**：`bb-lock` 锁死流程完整性（反自批改、单模块隔离、根配置防护、暂存区 SHA-256 绑定、全量 `R1..Rn` 对账表及含恶意合并检测的 CI 历史审查）。它强制盲审不可跳过，并让审后任何一行偷改在密码学上必然暴露，但白话摘要是否符合你的真实业务意图仍由真人最终核定。
- **隔离沙箱执行**：`check-module`、`verify --ci` 与 `--extra-check-cmd` 均在临时副本中运行，自动剥离 `LD_PRELOAD`/`PYTEST_ADDOPTS`/`NODE_OPTIONS` 等高危环境变量，拦截越界软链接与裸 shell 调用。对不可信第三方代码建议配合 GitHub Actions 临时容器运行。
- **100% 断网自证**：CI 内置禁网单测（禁用 Python `socket` 全流程跑通），零字节外传。

---

## 与 1 号开源仓配合使用

- **事前锁边界**：[`greenaxis-ai/blackboard-lock`](https://github.com/greenaxis-ai/blackboard-lock)（写代码前锁白话、写完盲反译对账、提交硬门禁）
- **事后验纯度**：[`greenaxis-ai/ga-energy-label`](https://github.com/greenaxis-ai/ga-energy-label)（人机共创五级能效标与文档脱水自检）

---

## 开源许可与出品主体

本项目由 **绿轴（无锡）科技有限公司**（`Green Axis (Wuxi) Technology Co., Ltd.`）基于 **PoHA（Proof of Human-Accountable Action，可归责行为证明）** 开源生态发布，代码遵循 [`Apache-2.0`](./LICENSE) 协议，商标边界见 [`NOTICE`](./NOTICE)，贡献协议见 [`CLA.md`](./CLA.md)。
