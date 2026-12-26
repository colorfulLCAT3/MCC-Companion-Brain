"""Run from repo root with python -m brain, or use the absolute run.py path."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

from brain.agent import CompanionBrain, plain_chat
from brain.bridge_client import BridgeError, MCC, field
from brain.config import BrainConfig, parse_env_file
from brain.llm import LLMError, create_llm_client
from brain.memory import MemoryStore


def rpc(brain, msg):
    """MCP stdio server for a local, trusted operator."""
    if not isinstance(msg, dict) or "id" not in msg:
        return None
    reply = {"id": msg["id"], "jsonrpc": "2.0"}
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return dict(reply, error={"code": -32602, "message": "invalid params"})
    if method == "initialize":
        version = params.get("protocolVersion")
        if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            version = "2025-06-18"
        result = {"protocolVersion": version, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "mcc-companion-brain", "version": "0.1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": t.name, "description": t.description,
                             "inputSchema": t.parameters} for t in brain.tools()]}
    elif method == "tools/call":
        try:
            data = brain.execute(params["name"], params.get("arguments", {}))
            failed = False
        except (BridgeError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            data, failed = {"error": str(exc)[:200]}, True
        result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                  "isError": failed}
    else:
        return dict(reply, error={"code": -32601, "message": "method not found"})
    return dict(reply, result=result)


def serve(brain):
    for line in sys.stdin:
        try:
            reply = rpc(brain, json.loads(line))
        except json.JSONDecodeError:
            reply = {"id": None, "jsonrpc": "2.0", "error": {"code": -32700, "message": "invalid JSON"}}
        if reply:
            print(json.dumps(reply, ensure_ascii=False), flush=True)


def listen(brain, llm):
    """Only new public mentions trigger model calls. No privileged tools on a chat turn."""
    config = brain.config
    while True:
        try:
            player = brain.bridge.call("mcc_player_state")
            if str(field(player, "username", "")).casefold() != config.bot_name.casefold():
                raise SystemExit("Set BOT_NAME to the connected account before listening.")
            for event in brain.poll():
                if event.get("type") == "wakeup":
                    print(json.dumps(event, ensure_ascii=False), flush=True)
                    continue
                try:
                    reply = brain.turn(llm, json.dumps(event, ensure_ascii=False), local=False)
                    print(json.dumps({"sender": event["sender"], "draft": reply}, ensure_ascii=False), flush=True)
                    if brain.chat:
                        brain.bridge.call("mcc_send_chat", text=plain_chat(reply))
                except (LLMError, ValueError) as exc:
                    print(type(exc).__name__, "no reply sent", file=sys.stderr)
        except BridgeError:
            brain.bridge.reset()
            brain.inbox = type(brain.inbox)(config)
            print("Waiting for MCC. Reconnecting without replaying actions.", file=sys.stderr)
            time.sleep(3)
        time.sleep(config.poll_interval_sec)


def main():
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description="Minecraft Console Client companion")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="serve MCP to a local client")
    mode.add_argument("--listen", action="store_true", help="draft short responses to new mentions")
    mode.add_argument("--ask", help="run a local LLM turn")
    parser.add_argument("--move", action="store_true", help="enable local movement tools")
    parser.add_argument("--chat", action="store_true", help="allow sending plain chat")
    parser.add_argument("--permit", type=json.loads, help="one exact local tool call for this process")
    parser.add_argument("--env", type=Path, default=Path("data/local/brain.env"))
    args = parser.parse_args()
    settings = parse_env_file(args.env)
    cfg = BrainConfig.load(args.env)
    bridge = MCC(url=os.environ.get("MCC_MCP_URL") or settings.get("MCC_MCP_URL"),
                 token=os.environ.get("MCC_MCP_AUTH_TOKEN") or settings.get("MCC_MCP_AUTH_TOKEN"))
    if not (args.stdio or args.listen or args.ask):
        print("MCC tools:", len(bridge.discover()))
        print(json.dumps(bridge.call("mcc_player_state"), ensure_ascii=False))
        return
    memory = MemoryStore(cfg.memory_dir)
    try:
        if args.permit is not None and not args.ask:
            parser.error("--permit requires --ask and is never accepted in persistent configurations")
        brain = CompanionBrain(cfg, memory, bridge, move=args.move, chat=args.chat, permit=args.permit)
        if args.stdio:
            serve(brain)
        else:
            llm = create_llm_client(cfg)
            if args.listen:
                listen(brain, llm)
            else:
                print(brain.turn(llm, args.ask))
    finally:
        memory.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BridgeError as exc:
        raise SystemExit(str(exc)) from None
    except LLMError:
        raise SystemExit("Model request failed. Check provider, model and credentials.") from None
