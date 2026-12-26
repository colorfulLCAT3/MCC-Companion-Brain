# MCC Companion Brain

A Python teammate for [Minecraft Console Client](https://github.com/MCCTeam/Minecraft-Console-Client). Connect to MCC's built-in MCP server, remember places and plans across sessions, and wake on mentions or world conditions. Python 3.11+ standard library only.

你说「明天我们去海边建个家吧」，队友可以先记成提议。等你下次上线，它能想起这件事。至于在哪里动工、要不要拆东西，得另行决定。

这个仓库只有普通 Minecraft 的 Python 大脑。客户端使用上游 MCC 的实验性 MCP 服务。玩模组整合包请看独立的 [GTNH Companion](https://github.com/colorfulLCAT3/GTNH-Companion)。

## 先离线试

在仓库根目录运行。单测使用本地模拟值，不需要账号、API Key 或服务器。

```sh
python -B -m unittest discover -s brain -p "test_*.py"
```

## 连接 MCC

1. 使用含 [McpServer](https://github.com/MCCTeam/Minecraft-Console-Client/blob/0ae127bd2fd4f7e4b651cad6895726b40feb0db6/MinecraftClient/ChatBots/McpServer.cs) 的 MCC 版本。先按上游说明配置一个获准使用的游戏账号与服务器。在 MCC 生成的配置中修改已有小节，避免重复定义。背包、地形、实体处理开关按需在 MCC 开启。
2. 在 MCC 和 Python 所在进程中设置相同的环境变量 `MCC_MCP_AUTH_TOKEN`，使用自己的随机值。只绑定本机回环地址。下面是需要调整的 MCC 配置。

```toml
[ChatBot.McpServer]
Enabled = true

[ChatBot.McpServer.Transport]
BindHost = "127.0.0.1"
Port = 33333
Route = "/mcp"
RequireAuthToken = true
AuthTokenEnvVar = "MCC_MCP_AUTH_TOKEN"
```

3. 复制 [brain.env.example](brain.env.example) 为 `data/local/brain.env`，填实际角色名和允许唤醒它的玩家名。环境变量优先。不同存档、服务器或角色请分配不同的 MEMORY_DIR。启动 MCC 并进入游戏，然后运行 `python -B -m brain`，检查工具发现和玩家状态。此步骤不会调用模型。

## 两种用法

**接入 Codex 或其他本地 MCP 客户端**。命令为 `python -B /绝对路径/run.py --stdio`，给 MCP 子进程传入上面的 MCC 令牌。使用 Codex CLI 可注册为

```sh
codex mcp add mcc_brain -- python -B /absolute/path/to/run.py --stdio
```

无需另配模型 API Key。先调用 search_memory、record_proposal、save_landmark、schedule_wakeup 或 mcc_player_state。MCC 离线时仍提供本地工具。重新连接后刷新工具列表。poll_events 第一次只建立公屏基线，此后每次取新点名与到期提醒。由宿主决定何时轮询。未轮询时不会自行唤醒宿主。

**独立运行**。配置自己的 OpenAI 兼容接口或 Gemini 模型与密钥，再用下面的命令。一个角色尽量只有一个控制端。

```sh
python -B -m brain --ask "看看背包，然后帮我记下明天去海边的提议"
python -B -m brain --listen
```

- 本地提问支持多轮工具调用。记录写进本地 SQLite 和 Markdown，任务提议不会自行升级为授权。listen 轮询 MCC，空闲期不调用模型，收到新点名时生成草稿。提醒到期仅输出复查事件。公屏发言可能经过服务器插件改写，因此公屏回合没有本地工具权限，也不会收到私有记忆。启用监听会把点名和之前两分钟内最多八句公屏发给你配置的模型，先确认其他玩家和服务器允许。聊天记录窗口有限，断线期间可能漏消息。
- 默认禁止所有游戏写入。给本地入口显式增加 `--move` 可开放移动、朝向、切换快捷栏等操作。加 `--chat` 可发送短文本，并允许 listen 自动发送草稿。实际工具以 MCC 公布的名称、[本地白名单](brain/agent.py)和服务器能力为准。不能执行 MCC 内部命令，禁止直接传送和危险寻路选项。
- 对挖掘、放置、物品操作，只有本机 `--ask` 模式能用 `--permit` 传一次参数完全匹配的 JSON，例如 `{"name":"mcc_dig_block","arguments":{"x":10,"y":65,"z":20}}`。仅在确认位置与方块、获准操作后使用。一次进程中发出请求前即消耗，即使超时也不会重试。此选项不能存进 stdio 或监听配置。大模型没有控制宿主机的通用工具。
- 本地工具会接触真实服务器数据。只把回环服务接给可信进程，别把原始 MCC 接口直接暴露给不受信任的客户端。API 额度、模型选择和服务器自动化规则由使用者自行确认。

## 验证范围

使用上游基线 `0ae127b` 的 MCC 嵌入式 HTTP 服务、模拟的游戏能力层测试了握手、工具发现、玩家状态、时间、公屏读取与模拟发言。尚未在普通 Minecraft 服务器上验证整套行为。上游版本差异、聊天格式与功能开关会影响可用性。

[MIT](LICENSE) · This project is independent of MCC and Mojang.
