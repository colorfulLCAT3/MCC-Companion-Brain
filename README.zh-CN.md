# MCC Companion Brain

[English](README.md) · **简体中文**　|　[部署](#部署) · [接入 Codex](#接入-codex) · [独立运行](#独立运行) · [操作权限](#操作权限) · [常见问题](#常见问题)

给 Minecraft Java 版的队友一份能带到下次上线的记忆。**[Minecraft Console Client（MCC）](https://github.com/MCCTeam/Minecraft-Console-Client) 负责登录和操作角色，这个仓库提供 Python 大脑。** 你可以在 Codex 里跟它商量，也可以让它在游戏里听到点名后回话。

> **今天，在 Codex 里**　“记下这片海滩，坐标是 120、64、−80。明天我们在这儿建个家怎么样？”
>
> **明天，换个新会话**　“昨天那片海滩在哪来着？我们定下来要搬了吗？”

它可以把海滩存成地标，把搬家记成提议。下次从磁盘读回来，两件事都还在。你们可以接着商量，房子也不会因为随口一句话就被拆了。下面这个例子关着 Minecraft 也能试。

**Python 3.11+ · 只用标准库 · MIT · 实验阶段**

玩的是格雷科技：新视野 2.9.3？请看 [GTNH Companion](https://github.com/colorfulLCAT3/GTNH-Companion)，那里有专用 Forge 客户端、任务书和矿脉工具。

## 我能用它做什么？

| 你想做的事 | 用哪个入口 | 实际效果 |
| --- | --- | --- |
| 在 Codex 里看角色状态 | `--stdio` | 让模型查询血量、背包、玩家、实体和方块，具体取决于 MCC 支持的功能。 |
| 在本机给队友一件事做 | `--ask` | 模型读取记忆和游戏状态，在一轮对话内调用允许的工具。 |
| 让朋友在游戏里找它聊天 | `--listen` | 公屏有人点名，它在终端写一条回复草稿。加 `--chat` 才发到游戏里。 |
| 提醒自己下次再看 | `schedule_wakeup` | 设一个时间，或者等天亮、入夜、玩家上线、玩家回来、地标已知时提醒一次。 |

**公屏点名只用来聊天。** 独立监听器处理玩家消息时，模型拿不到私人记忆，也不能调用游戏工具。想让它查背包或走到某处，请从本机 Codex 或 `--ask` 下达任务。提醒到期也不会自动授予操作权限。

## 部署

以下示例使用 PowerShell 7。Python 命令都在仓库根目录运行。如果你要和队友同时在线，请为它准备一个服务器允许使用的独立账号。

### 1. 下载大脑

```powershell
git clone https://github.com/colorfulLCAT3/MCC-Companion-Brain.git
cd MCC-Companion-Brain
python --version
python -B -m unittest discover -s brain -p "test_*.py"
New-Item -ItemType Directory -Force data/local | Out-Null
if (!(Test-Path data/local/brain.env)) { Copy-Item brain.env.example data/local/brain.env }
```

不用装 pip 依赖。单元测试不需要模型密钥或服务器。只想先看看跨会话记忆，可以直接跳到[接入 Codex](#接入-codex)。

打开 `data/local/brain.env`，按[配置模板](brain.env.example)改下面几项，把示例名字换成实际游戏名。

```dotenv
BOT_NAME=Companion
OWNER_PLAYERS=Alex
REQUIRE_MENTION=true
RESPOND_TO_NON_OWNERS=false
MCC_MCP_URL=http://127.0.0.1:33333/mcp
```

`BOT_NAME` 填登录 MCC 的角色名。`OWNER_PLAYERS` 填可以叫醒它的玩家名，多人用英文逗号分隔。想让全服玩家都能点名，把 `RESPOND_TO_NON_OWNERS` 改为 `true`。他们仍然只能聊天。

### 2. 打开 MCC 自带的 MCP 服务

单独[安装 MCC](https://mccteam.github.io/guide/installation.html)，选择带 [McpServer](https://github.com/MCCTeam/Minecraft-Console-Client/blob/0ae127bd2fd4f7e4b651cad6895726b40feb0db6/MinecraftClient/ChatBots/McpServer.cs) 的版本。先按 [MCC 配置指南](https://mccteam.github.io/guide/configuration.html)让角色成功进服一次，再退出 MCC。

编辑 MCC 生成的 `MinecraftClient.ini`，在已有小节里改值，避免重复添加同名小节。`Main.Advanced` 下面三项分别负责地形、背包和实体，按需开启。

```toml
[Main.Advanced]
TerrainAndMovements = true
InventoryHandling = true
EntityHandling = true

[ChatBot.McpServer]
Enabled = true

[ChatBot.McpServer.Transport]
BindHost = "127.0.0.1"
Port = 33333
Route = "/mcp"
RequireAuthToken = true
AuthTokenEnvVar = "MCC_MCP_AUTH_TOKEN"
```

**首次配置时**，在大脑目录生成本地连接令牌。已有令牌就跳过。这串值只用来让 Python 和 MCC 相互连接，跟模型 API Key 分开保管。

```powershell
$token = python -B -c "import secrets; print(secrets.token_hex(32))"
Add-Content data/local/brain.env "`nMCC_MCP_AUTH_TOKEN=$token"
```

**每次启动 MCC 时**，从大脑目录执行下面三行。把安装目录和程序名换成你自己的。第一行把同一份令牌交给当前终端，随后启动的 MCC 才能读到它。保持这个窗口开着。

```powershell
$env:MCC_MCP_AUTH_TOKEN = (Get-Content data/local/brain.env | Where-Object { $_ -match '^MCC_MCP_AUTH_TOKEN=' } | Select-Object -Last 1).Split('=', 2)[1]
Set-Location 'D:\MCC'
.\MinecraftClient.exe
```

### 3. 确认能看到角色

在大脑目录打开**第二个终端**。等角色进服后运行

```powershell
python -B -m brain
```

看到 `MCC tools:`、工具数量和带角色名的玩家状态，就说明本地连接通了。这一步不会请求模型。工具数量包含上游提供、但大脑会过滤掉的工具。接下来选一种方式控制角色就好。

## 接入 Codex

已经在用 Codex 或其他支持 MCP 的客户端，可以走这条路。项目无需额外配置模型 API Key。

```powershell
$python = python -B -c "import sys; print(sys.executable)"
$entry = (Resolve-Path .\run.py).Path
codex mcp add mcc_brain -- $python -B $entry --stdio
codex mcp list
```

注册后重新打开会话。其他 [MCP 客户端](https://developers.openai.com/codex/mcp/)也可以把命令设为同一个 Python 程序，依次传入 `-B`、[run.py](run.py) 的绝对路径、`--stdio`。脚本会按仓库位置找配置。客户端通过 **stdio 连接大脑**，大脑再通过 HTTP 连接 MCC。

**先试两句话，分两个会话发。** 这个实验不需要登录 Minecraft。

> 用 save_landmark 把主世界（维度 0）的 120、64、−80 记成“海滩”。再用 record_proposal 记下“明天去海滩建家”。暂时不做任何游戏操作。

> 用 search_memory 查一下，“海滩”在哪儿？我们说要去建家这件事是什么状态？

你应该能看到坐标和 `status: proposal`。接通 MCC 后，再试“用 mcc_player_state 和 mcc_inventory_snapshot 看看我的角色身上带了什么”。如果注册时 MCC 没在线，先刷新 MCP 工具列表。

要读取点名事件，先调用一次 `poll_events` 建立聊天基线，等玩家发了新消息再调用一次。由宿主决定多久轮询一次。注册了 MCP 服务，模型也不会在后台一直醒着。

## 独立运行

适合想用终端问一句，或让角色在公屏长时间待命的玩家。在 `data/local/brain.env` 中选一列填写。模型名和密钥用自己服务商提供的值。本机任务需要支持工具调用的模型。

| 设置 | OpenAI 兼容接口 | Gemini 原生接口 |
| --- | --- | --- |
| `LLM_PROVIDER` | `openai_compatible` | `gemini` |
| `LLM_BASE_URL` | 服务商的 API 根地址，例如 `https://api.openai.com/v1` | `https://generativelanguage.googleapis.com/v1beta` |
| `LLM_MODEL` | 你能使用的模型 ID | 不带 `models/` 前缀的模型 ID |
| `LLM_API_KEY` | 该服务商的密钥 | 你的 Gemini 密钥 |

本机 OpenAI 兼容服务可以用 localhost 地址，服务允许时可不填密钥。切换服务商时连同根地址一起改，避免把密钥发到错误的服务。非空的环境变量会覆盖文件里的值。兼容接口的密钥留空时，程序还可能读取 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`，切换前先检查当前环境。

```powershell
python -B -m brain --ask "看看我现在的血量和背包。"
python -B -m brain --listen
```

监听器启动后，让 **Alex** 在公屏打一句 `@bot 你好`，终端应该出现一条 `draft`。想让角色开口，用 `Ctrl+C` 停止，再运行 `python -B -m brain --listen --chat`。默认系统提示词用中文，可在 [agent.py](brain/agent.py) 的 `CONTEXT_PROMPT` 修改。

监听器默认每两秒检查一次本机 MCC。没人叫它时不请求模型。每条符合条件的新消息都可能产生 API 费用，还会将之前两分钟内最多八条公屏消息作为语境交给模型。私聊和系统消息会被过滤。请先确认服务器规则和玩家意愿。

## 操作权限

对于 Codex，在服务器启动参数的 `--stdio` 后面加上需要的 `--move` 或 `--chat`，再重启 MCP 服务。想在获准的测试世界里只试一次转头，可以运行 `python -B -m brain --move --ask "原地看向最近的树，不要走动。"`。

| 入口 | 默认行为 | 显式开启 |
| --- | --- | --- |
| `--stdio` 或 `--ask` | 查询游戏、读写本地记忆 | `--move` 开放移动、转头、切快捷栏等控制。`--chat` 允许发简短公屏消息。 |
| `--listen` | 草稿和到期提醒只显示在终端 | `--chat` 自动发出回复。玩家消息不能调用工具。 |
| 仅 `--ask` | 不挖掘、不放置、不转移或使用物品 | `--permit` 只允许本次进程调用一次指定工具，参数必须完全匹配。 |

授权格式示例为 `{"name":"mcc_dig_block","arguments":{"x":10,"y":65,"z":20}}`。先亲自确认方块和权限再使用。请求发出前就会消耗授权，超时也不会重试。支持范围见[工具白名单](brain/agent.py)。大脑不开放 MCC 内部命令、危险寻路参数和直接传送。

**记忆保存在本机**的 `data/local/brain/memory.db`，旁边的 `notes.md` 可以直接阅读。本机模型回合可能会把记忆摘要和工具结果交给模型。不同服务器和角色请用不同的 `MEMORY_DIR`。备份前先停止大脑，再复制整个记忆目录。提交问题时请去掉密钥、原始日志、记忆和坐标。

## 常见问题

| 现象 | 先检查哪里 |
| --- | --- |
| 连接被拒绝或 HTTP 401 | MCC 是否已经进服？是否从加载令牌的终端启动？核对端口、路由和令牌来源。 |
| 只有记忆工具 | 先跑 `python -B -m brain`，再重连 MCP 客户端。检查 MCC 版本和功能开关。 |
| `@bot` 没回应 | 检查角色名、允许唤醒的玩家、消息是否在启动后发出。MCC 必须能把它识别成公屏玩家聊天。只看到草稿时，检查是否启用 `--chat`。 |
| 提醒没出现 | 保持监听器运行或调用 `poll_events`。`player_returned` 要先观察到离线，想检查玩家当前是否在线用 `player_online`。 |

**验证范围**　用上游 `0ae127b` 的 MCC 嵌入式 HTTP MCP 服务配合模拟游戏数据，测过握手、发现工具、角色状态、聊天和 stdio 调用。普通 Minecraft 服务器上的完整流程还没实测，断线期间可能漏消息。

[MIT](LICENSE) · [反馈可复现的问题](https://github.com/colorfulLCAT3/MCC-Companion-Brain/issues) · 独立社区项目，与 MCC 和 Mojang 官方无隶属关系。
