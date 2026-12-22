<p>
  <a href="https://www.tiangongqs.com/"><img src="docs/logo-guoji-quantum.png" alt="CETC 国基量子" height="40"></a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://www.tiangongqs.com/cloud/circuit"><img src="docs/logo-quantum-cloud.png" alt="量子计算云平台" height="40"></a>
</p>

# GJQ Runtime MCP Server

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastMCP](https://img.shields.io/badge/FastMCP-2.0--3.x-6E40C9)](https://gofastmcp.com/)
[![gjq-client 0.2.4+](https://img.shields.io/badge/gjq--client-0.2.4%2B-0A7EA4)](https://pypi.org/project/gjq-client/)
[![License Apache 2.0](https://img.shields.io/badge/License-Apache--2.0-green)](https://www.apache.org/licenses/LICENSE-2.0)

一个基于模型上下文协议（MCP）的服务器，把你的 AI 助手连接到[国基量子计算云平台](https://www.tiangongqs.com/)与本地量子模拟器。配置完成后，你可以直接用自然语言让 AI 查看可用量子设备、运行量子线路、查看计算结果并管理作业。

<img src="docs/brief.png" alt="GJQ Runtime MCP Server 概览" width="800">

---

## 功能特性

- **量子设备访问** — 查看和筛选可用的量子计算机与云端模拟器
- **离线本地运行** — 内置本地模拟器 `FAS-LOCAL`，无需账号和网络即可快速试跑
- **智能设备推荐** — 提交前按线路规模与实时排队推荐合适的量子设备
- **线路采样** — 执行量子线路并获取测量统计结果
- **期望值估计** — 计算指定观测量的期望值
- **作业管理** — 列出、等待和查看作业的状态、结果、日志与详情
- **独占会话（Session）** — 在支持的云端设备上创建独占会话，集中运行一组相关作业

### 支持的客户端

Codex、Cursor、Claude（Claude Desktop / Claude Code）、Antigravity、WorkBuddy — 详见下方[配置说明](#3-连接-ai-客户端)。

---

## 环境要求

- **Python**：3.12 及以上版本
- **国基量子云平台API KEY**：访问云端设备时需要，前往[国基量子云平台](https://www.tiangongqs.com/cloud/circuit)获取 API Key
  - 仅本地体验或试跑小规模线路可使用内置 `FAS-LOCAL`，无需API KEY

---

## 安装与配置

### 1. 安装项目

在终端中依次执行以下命令，创建独立的 Python 环境并安装依赖：

```bash
git clone https://github.com/guoji-quantum/gjq-runtime-mcp-server.git
cd gjq-runtime-mcp-server
python -m venv .venv
```

激活虚拟环境并安装：

```bash
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

pip install -e .
```

> 可选：如果经常在本地运行较复杂的线路，可执行 `pip install -e ".[aer]"` 安装本地加速引擎。

安装完成后，可运行 `python -m gjq_runtime_mcp_server` 检查是否能正常启动，看到启动提示后按 `Ctrl + C` 退出即可。

---

### 2. 准备 API Key（使用云端时需要）

1. 打开[国基量子云平台](https://www.tiangongqs.com/cloud/circuit)并复制你的 API Key。
2. 你可以任选以下三种方式之一填入：
   - **推荐方式**：填在下文客户端配置的 `GJQ_API_KEY` 中。
   - **本地文件**：将 `.env.example` 复制为 `.env`，填入 `GJQ_API_KEY=你的_api_key`。
   - **对话配置（不推荐）**：先完成客户端连接，之后在对话中告诉 AI 帮你配置账号即可，例如：

     ```text
     帮我配置国基量子云账号，API Key是<此处替换为你的api_key>。
     ```

---

### 3. 连接 AI 客户端

**点击左侧小三角展开**你使用的客户端，按步骤完成配置即可。

> [!TIP]
> - 请将示例中的路径占位符替换为你电脑上该项目的**实际完整路径**（例如 Windows `D:\\projects\\gjq-runtime-mcp-server`，macOS / Linux `/Users/you/projects/gjq-runtime-mcp-server`）。
> - 在 Windows 的 JSON / TOML 配置文件中，路径请使用**双反斜杠 `\\`**；macOS / Linux 使用**正斜杠 `/`**。

<details>
<summary><strong>Codex</strong></summary>

1. 打开或新建配置文件：
   - **Windows**：`%USERPROFILE%\.codex\config.toml`
   - **macOS / Linux**：`~/.codex/config.toml`
2. 粘贴以下配置（注意使用 TOML 格式，表名为 `mcp_servers`）：

   **Windows**
   ```toml
   [mcp_servers.gjq-runtime]
   command = "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠\\.venv\\Scripts\\python.exe"
   args = ["-m", "gjq_runtime_mcp_server"]
   cwd = "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠"

   [mcp_servers.gjq-runtime.env]
   GJQ_API_KEY = "你的_api_key"
   ```

   **macOS / Linux**
   ```toml
   [mcp_servers.gjq-runtime]
   command = "你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python"
   args = ["-m", "gjq_runtime_mcp_server"]
   cwd = "你的gjq-runtime-mcp-server文件夹路径使用正斜杠"

   [mcp_servers.gjq-runtime.env]
   GJQ_API_KEY = "你的_api_key"
   ```
3. 保存文件并重启 Codex（或新建对话），即可生效。

</details>

<details>
<summary><strong>Cursor</strong></summary>

1. 打开或新建配置文件：
   - **仅当前项目**：项目根目录下的 `.cursor/mcp.json`
   - **所有项目通用**：`~/.cursor/mcp.json`（Windows 为 `%USERPROFILE%\.cursor\mcp.json`）
2. 粘贴以下配置：

   **Windows**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠\\.venv\\Scripts\\python.exe",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "cwd": "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠",
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```

   **macOS / Linux**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "cwd": "你的gjq-runtime-mcp-server文件夹路径使用正斜杠",
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```
3. 完全退出并重新打开 Cursor。
4. 进入 **Settings → MCP**（或按 `Ctrl/Cmd + Shift + P` 打开 `Open Customize` → `MCPs`），确认 `gjq-runtime` 已开启并显示绿点。

</details>

<details>
<summary><strong>Claude（Claude Desktop / Claude Code）</strong></summary>

#### Claude Desktop
1. 打开或新建配置文件：
   - **Windows**：`%APPDATA%\Claude\claude_desktop_config.json`
   - **macOS**：`~/Library/Application Support/Claude/claude_desktop_config.json`
2. 粘贴以下配置：

   **Windows**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠\\.venv\\Scripts\\python.exe",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```

   **macOS**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```
3. 保存后完全退出并重启 Claude Desktop，在对话输入框的工具列表中即可看到 `gjq-runtime`。

#### Claude Code
1. 在终端运行以下命令：

   **Windows**
   ```bash
   claude mcp add gjq-runtime -e GJQ_API_KEY=你的_api_key -- 你的gjq-runtime-mcp-server文件夹路径\.venv\Scripts\python.exe -m gjq_runtime_mcp_server
   ```

   **macOS / Linux**
   ```bash
   claude mcp add gjq-runtime -e GJQ_API_KEY=你的_api_key -- 你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python -m gjq_runtime_mcp_server
   ```
2. 运行 `claude mcp list` 确认已添加成功。

</details>

<details>
<summary><strong>Antigravity</strong></summary>

1. 打开或新建全局配置文件：
   - **Windows**：`%USERPROFILE%\.gemini\config\mcp_config.json`
   - **macOS / Linux**：`~/.gemini/config/mcp_config.json`
2. 粘贴以下配置：

   **Windows**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠\\.venv\\Scripts\\python.exe",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```

   **macOS / Linux**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "command": "你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```
3. 保存并重新加载 Antigravity，在 **Additional Options (...) → MCP Servers** 中确认 `gjq-runtime` 已连接。

</details>

<details>
<summary><strong>WorkBuddy</strong></summary>

1. 打开或新建配置文件：
   - **所有项目通用**：`~/.workbuddy/mcp.json`（Windows 为 `%USERPROFILE%\.workbuddy\mcp.json`）
   - **仅当前项目**：项目根目录下的 `.workbuddy/mcp.json`
2. 粘贴以下配置：

   **Windows**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "type": "stdio",
         "command": "你的gjq-runtime-mcp-server文件夹路径使用双反斜杠\\.venv\\Scripts\\python.exe",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```

   **macOS / Linux**
   ```json
   {
     "mcpServers": {
       "gjq-runtime": {
         "type": "stdio",
         "command": "你的gjq-runtime-mcp-server文件夹路径使用正斜杠/.venv/bin/python",
         "args": ["-m", "gjq_runtime_mcp_server"],
         "env": {
           "GJQ_API_KEY": "你的_api_key"
         }
       }
     }
   }
   ```
3. 保存后在 WorkBuddy 的 MCP 设置中刷新或重启应用，确认 `gjq-runtime` 显示已连接。

</details>

---

## 开始使用

连接成功后，点击下方任意示例右上角的 **复制** 按钮，直接发送给 AI 助手即可体验：

**1. 查看可用设备**

```text
帮我列出当前所有可用的量子设备和模拟器，按空闲程度排一下。
```

**2. 在本地运行第一个贝尔态线路**（无需 API Key）

```text
用本地模拟器 FAS-LOCAL 跑一个贝尔态线路，采样 256 次。
```

> 预期会得到大约一半 `00`、一半 `11` 的测量结果。

**3. 让 AI 帮你选择适合你的线路的量子设备**（只读）

```text
我有一条 28 比特、包含很多非近邻双比特门的线路，先别提交，帮我看看是否适合在MPS模拟器上跑，在哪个设备跑比较好？
```

> AI 会根据线路特征，结合设备限制和实时排队给出推荐量子设备与建议参数；如果触发预警或无可用云端设备，会先向你说明原因并等待确认后再提交。

也可以带上具体目标提问：

```text
这条不带测量的线路要做精确期望值估计（shots=0，观测量 XX），推荐哪个设备和配置？
```

```text
帮我看看这条线路能不能纯离线用本地 FAS-LOCAL 跑？
```

**4. 在云端运行并查看作业**

```text
帮我在云端 FAS-CPU 上跑一个贝尔态采样，1024 次，跑完把结果和执行日志发给我。
```

**5. 查询某个作业的进度**

```text
帮我查一下刚才那个作业的状态和结果。
```

**6. 使用独占会话**

```text
找一个支持 Session 的量子设备，新建一个 10 分钟的会话，连续提交两个采样作业，跑完后关闭会话。
```

> [!TIP]
> 配套的 Agent Skill 已独立维护在 [guoji-quantum/skills](https://github.com/guoji-quantum/skills)，可为 AI 提供完整的后端选型、MPS 预警与排障引导。使用 [skills CLI](https://github.com/vercel-labs/skills) 一键安装：
>
> ```bash
> npx skills add guoji-quantum/skills --skill gjq-quantum-runtime
> ```
>
> 也支持作为 `gjq-skills` 插件安装：Claude Code（`/plugin marketplace add guoji-quantum/skills` → `/plugin install gjq-skills@guoji-quantum`）、Codex（`codex plugin marketplace add guoji-quantum/skills` → `codex plugin add gjq-skills@guoji-quantum`）、Antigravity（克隆仓库后执行 `agy plugin install ./gjq-skills` 或直接克隆至 `~/.gemini/config/plugins/gjq-skills`）以及 Cursor，详见 [skills 仓库说明](https://github.com/guoji-quantum/skills)。

---

## 可用工具与更多选项

日常使用无需记忆工具名，直接向 AI 描述需求即可。如需了解服务器提供的全部能力，可展开下方目录查看。

<details>
<summary><strong>查看全部工具与内置示例（14 个工具）</strong></summary>

| 分类 | 工具 | 说明 |
|------|------|------|
| **账号** | `configure_account` | 配置并保存云平台 API Key |
| | `get_account_info` | 查看当前账号状态、版本与云端配额 |
| **设备** | `list_backends` | 列出并筛选可用的量子设备与模拟器 |
| | `get_backend_info` | 查看单个设备的状态、配置与校准信息 |
| | `recommend_backend` | 按待提交线路估算复杂度、检查MPS预警并推荐合适设备 |
| | `transpile_circuit` | 提交前按目标设备预转译线路 |
| **计算** | `run_sampler` | 提交采样作业 |
| | `run_estimator` | 提交期望值估计作业 |
| **作业** | `list_jobs` | 列出当前账号的云端作业与本地作业 |
| | `get_job` | 查询作业状态、结果、日志与详情 |
| **会话** | `list_sessions` | 列出当前待生效或运行中的会话 |
| | `create_session` | 创建独占会话 |
| | `get_session` | 查看会话详情及会话内的作业列表 |
| | `close_session` | 关闭会话 |

此外，服务器还内置了 `gjq://guide`（设备使用说明）以及 6 个开箱即用的示例线路（`bell-state`、`bell-state-no-measure`、`ghz-state`、`superposition`、`random`、`mps-ghz-10`）。

</details>

<details>
<summary><strong>常用环境变量与安全说明</strong></summary>

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `GJQ_API_KEY` | 空 | 云平台 API Key（仅本地运行时可留空） |
| `GJQ_LOCAL_ENGINE` | `auto` | 本地模拟引擎（`auto` / `aer` / `statevector`） |
| `GJQ_MAX_SHOTS` | `100000` | 单次作业允许的最大采样次数 |
| `GJQ_MAX_CLOUD_SUBMISSIONS` | `20` | 单次启动允许提交的云端作业上限（本地运行不计入） |
| `GJQ_MAX_WAIT_SECONDS` | `300` | 单次等待云端结果的最长时间（秒） |

**安全提醒**：API Key 属于个人凭据，请勿上传或提交 `.env` 文件；在共享环境中建议通过环境变量传入，或在对话配置时选择不写入本地文件。

</details>

---

## 相关链接

- 变更日志：[docs/Changelog v0.2.0.md](docs/Changelog%20v0.2.0.md)
- 环境变量模板：[.env.example](.env.example)
- Agent Skills 仓库：[guoji-quantum/skills](https://github.com/guoji-quantum/skills)
- 国基量子云平台：<https://www.tiangongqs.com/cloud/circuit>
- GJQ-Client使用指南：<https://tiangongqs.com/docs/zh_CN/framework/index.html>

## 许可证

本项目基于 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 许可。
