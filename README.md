# MCC Companion Brain

**English** · [简体中文](README.zh-CN.md)　|　[Setup](#setup) · [Codex](#codex) · [Standalone](#standalone) · [Permissions](#permissions) · [Troubleshooting](#troubleshooting)

Give a Minecraft Java Edition character a memory, a voice, and a reason to check back tomorrow. **[Minecraft Console Client (MCC)](https://github.com/MCCTeam/Minecraft-Console-Client) logs into the game. This Python project connects to it.** You can use an MCP client such as Codex or run a model directly.

> **You, in Codex** · “Remember the beach at 120, 64, −80. Maybe we should build there tomorrow.”
>
> **Later, in a fresh session** · “Where was that beach? Did we decide to move?”

The brain can store a landmark and a proposal separately. A fresh session can retrieve both from disk. No building or demolition has been authorized. Try this example below, even with Minecraft closed.

**Python 3.11+ · Standard library only · MIT · Experimental**

Playing GregTech: New Horizons 2.9.3? Use [GTNH Companion](https://github.com/colorfulLCAT3/GTNH-Companion) for its custom Forge client, quest book and ore tools.

## What can it do?

| You want to… | Use | What happens |
| --- | --- | --- |
| Check your character from Codex | `--stdio` | Your MCP client can query health, inventory, players, entities and blocks supported by MCC. |
| Give the character a local task | `--ask` | A model can inspect the game, reason over saved notes and call permitted tools for one turn. |
| Let friends talk to it in game | `--listen` | A new public mention produces a draft in your terminal. Add `--chat` to post it. |
| Remember to follow up | `schedule_wakeup` | A time, daylight condition, player presence or known landmark can trigger a one-shot review. |

**A public mention is a conversation.** Standalone chat turns have no tools or private memory. Use Codex or a local `--ask` turn for tasks that need game access. A reminder never authorizes an action.

## Setup

These examples use PowerShell 7. Run Python commands from the repository root. For a second character alongside your own, use a separate account permitted on that server.

### 1. Get the brain

```powershell
git clone https://github.com/colorfulLCAT3/MCC-Companion-Brain.git
cd MCC-Companion-Brain
python --version
python -B -m unittest discover -s brain -p "test_*.py"
New-Item -ItemType Directory -Force data/local | Out-Null
if (!(Test-Path data/local/brain.env)) { Copy-Item brain.env.example data/local/brain.env }
```

No `pip install` step. The tests run offline, without a model key. To try memory alone, jump to [Codex](#codex) now.

Edit `data/local/brain.env`. Change the existing lines in [the template](brain.env.example). Use your exact in-game names.

```dotenv
BOT_NAME=Companion
OWNER_PLAYERS=Alex
REQUIRE_MENTION=true
RESPOND_TO_NON_OWNERS=false
MCC_MCP_URL=http://127.0.0.1:33333/mcp
```

`BOT_NAME` is the account logged into MCC. `OWNER_PLAYERS` lists the humans who can wake the listener, separated by commas. Setting `RESPOND_TO_NON_OWNERS=true` lets other players mention it too. It grants no game permissions.

### 2. Enable MCC's built-in MCP server

[Install MCC](https://mccteam.github.io/guide/installation.html) separately. Use a build that includes [McpServer](https://github.com/MCCTeam/Minecraft-Console-Client/blob/0ae127bd2fd4f7e4b651cad6895726b40feb0db6/MinecraftClient/ChatBots/McpServer.cs). Follow [MCC's configuration guide](https://mccteam.github.io/guide/configuration.html) to get the character online once, then quit MCC.

Edit the existing sections in MCC's `MinecraftClient.ini`. Do not duplicate section headers. The three `Main.Advanced` switches are for terrain, inventory and entity queries. Enable the ones you need.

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

**Generate a shared local token once** in the brain folder. Skip this if you already have one. This protects the connection to MCC and is independent of your model API key.

```powershell
$token = python -B -c "import secrets; print(secrets.token_hex(32))"
Add-Content data/local/brain.env "`nMCC_MCP_AUTH_TOKEN=$token"
```

**Every time you start MCC**, load that same token into the launching shell. Change the directory and executable to your installation. Keep this terminal open.

```powershell
$env:MCC_MCP_AUTH_TOKEN = (Get-Content data/local/brain.env | Where-Object { $_ -match '^MCC_MCP_AUTH_TOKEN=' } | Select-Object -Last 1).Split('=', 2)[1]
Set-Location 'D:\MCC'
.\MinecraftClient.exe
```

### 3. Verify the connection

Open a **second terminal** in the brain folder. Wait for the character to join, then run

```powershell
python -B -m brain
```

Expect `MCC tools:` followed by a count and player JSON with your bot's username. This checks MCC without contacting a model. The count includes upstream tools that the brain filters out. Choose one controller below.

## Codex

Choose this route if you already use Codex or another MCP client. No separate model API key is needed by this project.

```powershell
$python = python -B -c "import sys; print(sys.executable)"
$entry = (Resolve-Path .\run.py).Path
codex mcp add mcc_brain -- $python -B $entry --stdio
codex mcp list
```

Reopen the session. For another [MCP client](https://developers.openai.com/codex/mcp/), use the same Python executable with arguments `-B`, the absolute path to [run.py](run.py), and `--stdio`. The script resolves the local config relative to the repo. The client talks to **the brain over stdio**. Only the brain needs to talk to MCC over HTTP.

**Try these two prompts in separate sessions.** They work without MCC or a Minecraft account.

> Use save_landmark to save Beach in dimension 0 at (120, 64, −80). Use record_proposal to suggest building there tomorrow. Don't take any game actions.

> Call search_memory. Where is Beach and what is the status of the plan?

Look for the coordinates and `status: proposal`. Once connected, try “Call mcc_player_state and mcc_inventory_snapshot. What am I carrying?” If you started offline, refresh the MCP tool list first.

For events, call `poll_events` once to establish the chat baseline, then again after a mention. Your MCP host decides when to poll. An open registration alone does not keep a model running.

## Standalone

Choose this route for a terminal assistant or an in-game chat listener. In `data/local/brain.env`, set **one** provider. Replace placeholders with values from your provider. Use a model with tool calling for local tasks.

| Setting | OpenAI-compatible | Native Gemini |
| --- | --- | --- |
| `LLM_PROVIDER` | `openai_compatible` | `gemini` |
| `LLM_BASE_URL` | Your API base, e.g. `https://api.openai.com/v1` | `https://generativelanguage.googleapis.com/v1beta` |
| `LLM_MODEL` | Model ID available to you | Model ID without `models/` |
| `LLM_API_KEY` | Your provider key | Your Gemini key |

For a local OpenAI-compatible server you can use a localhost base URL and omit the key if the server allows it. Set the base URL explicitly when switching providers. Never pair one provider's key with another provider's URL. Nonempty environment variables take precedence over the file. An empty key can fall back to `DEEPSEEK_API_KEY` or `OPENAI_API_KEY` for compatible endpoints. Check your shell before switching providers.

```powershell
python -B -m brain --ask "Check my health and inventory. Answer in English."
python -B -m brain --listen
```

After the listener starts, have **Alex** type `@bot hello` in public chat. The terminal should show a `draft`. To let the character answer publicly, stop with `Ctrl+C` and restart with `python -B -m brain --listen --chat`. The default system prompt is Chinese. To change the default language, edit `CONTEXT_PROMPT` in [agent.py](brain/agent.py).

The listener polls locally every two seconds by default. Idle polling makes no model calls. Each new eligible mention can incur API charges and sends up to eight preceding public messages from the last two minutes to your provider. Private and system messages are ignored. Confirm server rules and player consent first.

## Permissions

| Mode | Default | Explicit opt-in |
| --- | --- | --- |
| `--stdio` or `--ask` | Game queries and local memory tools | `--move` for movement, looking and hotbar controls. `--chat` for short public messages. |
| `--listen` | Drafts in the terminal, reminders printed locally | `--chat` posts replies. Chat senders cannot call tools. |
| `--ask` only | No digging, placing, transfers or item use | `--permit` allows one exact tool name and argument set for that invocation. |

For Codex, append `--move` or `--chat` after `--stdio` in the server arguments, then restart the MCP server. For a single local request, try `python -B -m brain --move --ask "Look at the nearest tree without walking."` in an approved test world.

For example, the permit format is `{"name":"mcc_dig_block","arguments":{"x":10,"y":65,"z":20}}`. Only supply it for a block you have personally checked and have permission to break. The grant is consumed before the request, including on timeout. See the [tool lists](brain/agent.py) for supported actions. Internal MCC commands, unsafe path flags and direct teleports are excluded.

**Memory stays on disk** in `data/local/brain/memory.db`, with a readable `notes.md`. Local model turns can include those notes and tool results. Use a different `MEMORY_DIR` for each server and character. Stop the brain before backing up its entire memory directory. Keep keys, logs, memory and coordinates out of bug reports.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Connection refused or HTTP 401 | Is MCC in game? Did you start it from the token-bearing shell? Compare the port, route and token source. |
| Only local tools show up | Run `python -B -m brain`, then reconnect your MCP client. Check MCC capabilities and version. |
| No response to `@bot` | Check `BOT_NAME`, the allowlist and that the message was sent **after** startup. MCC must recognize it as public player chat. Drafts need `--chat` to go public. |
| A reminder seems late | Run the listener or call `poll_events`. Set `player_returned` only if the player can be observed offline first. Use `player_online` for someone already online. |

**Verification.** Tested with MCC's embedded HTTP MCP host at upstream revision `0ae127b` and a simulated game layer. The handshake, tool discovery, state, chat and stdio path have been exercised locally. End-to-end play on a standard live server remains unverified. Messages during disconnects can be missed.

[MIT](LICENSE) · [Report a reproducible issue](https://github.com/colorfulLCAT3/MCC-Companion-Brain/issues) · Independent of MCC and Mojang.
