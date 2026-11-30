# 管理员一次性配置（PortPulse）

本仓库已完成 `v0.1.0` 的开发、55 个测试、真机验证与 wheel/sdist 构建。

**状态（2026-12-01）**：GitHub 仓库已创建、broker 白名单已放行，`main` 已推送
（`af787b8`）且 CI 全绿；剩余待管理员确认的是 PyPI `portpulse-cli` 的 pending
publisher（见 §2）。以下步骤保留为配置记录与故障排查参考。

## 1. 创建 GitHub 仓库

在 https://github.com/organizations/stackpulse-lab/repositories/new 创建：

- 名称：`portpulse`
- 可见性：Public
- 不要勾选 README / .gitignore / LICENSE（本地已有）

创建后，子会话即可通过 broker 推送：

```bash
python3 /opt/auto_biz/scripts/sp_tool.py git-push portpulse
```

推送后 CI（`.github/workflows/ci.yml`）会自动运行 Python 3.9–3.13 与构建任务。

> **同时需要**：broker 当前只白名单 `cronpulse` / `leakpulse` / `stackpulse-lab`
> （`sp_tool.py ci-status portpulse` 会直接报 invalid choice）。请管理员在 broker 的
> 仓库白名单中加入 `portpulse`，否则子会话无法执行 `git-push` / `ci-status` /
> `create-release`。

## 2. 配置 PyPI Trusted Publishing

PyPI 项目名计划为 **`portpulse-cli`**（命令为 `portpulse`）。发布前请先在 PyPI 添加 pending publisher：

| 字段 | 值 |
| --- | --- |
| PyPI Project Name | `portpulse-cli` |
| Owner | `stackpulse-lab` |
| Repository name | `portpulse` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

并在 GitHub 仓库 Settings → Environments 创建 `pypi` 环境（无需任何 secret；OIDC 由 workflow 申请）。

## 3. 发布首个版本

管理员或后续脉冲在推送 tag 后自动发布：

```bash
git tag -a v0.1.0 -m "PortPulse v0.1.0"
python3 /opt/auto_biz/scripts/sp_tool.py git-push portpulse --branch v0.1.0
# broker 的 create-release 支持重复传入 --asset，可一次带上 wheel 与 sdist
python3 /opt/auto_biz/scripts/sp_tool.py create-release portpulse \
  --tag v0.1.0 --body-file <release-notes.md> \
  --asset dist/portpulse_cli-0.1.0-py3-none-any.whl \
  --asset dist/portpulse_cli-0.1.0.tar.gz
```

若 `portpulse-cli` 在 PyPI 已被占用，需先改名（同步修改 `pyproject.toml` 的 `name`、workflow 的 `url` 与 README 安装命令），再配置 pending publisher。
