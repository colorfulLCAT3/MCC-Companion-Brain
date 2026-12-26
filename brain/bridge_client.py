"""Small synchronous Streamable HTTP client for MCC's loopback MCP server."""
import http.client
import itertools
import json
import os
from urllib.parse import urlsplit


class BridgeError(RuntimeError):
    pass


def field(obj, name, default=None):
    """MCC can return either PascalCase records or camelCase anonymous objects."""
    if not isinstance(obj, dict):
        return default
    return obj.get(name, obj.get(name[:1].upper() + name[1:], default))


def response_body(response, request_id):
    budget = 4 * 1024 * 1024
    if response.getheader("Content-Type", "").split(";")[0].strip() != "text/event-stream":
        raw = response.read(budget + 1)
        if len(raw) > budget:
            raise BridgeError("MCC response too large")
        return json.loads(raw)
    data = []
    while budget > 0:
        raw = response.readline(budget + 1)
        if not raw:
            break
        budget -= len(raw)
        line = raw.decode().rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            msg = json.loads("\n".join(data))
            if msg.get("id") == request_id:
                return msg
            data.clear()
    raise BridgeError("Missing MCC result in event stream")


class MCC:
    def __init__(self, url=None, token=None, timeout=12):
        u = urlsplit(url or os.getenv("MCC_MCP_URL", "http://127.0.0.1:33333/mcp"))
        if (u.scheme != "http" or u.hostname not in ("127.0.0.1", "::1")
                or u.username is not None or u.query or u.fragment):
            raise ValueError("MCC_MCP_URL must point to a loopback HTTP endpoint")
        self.host, self.port, self.path = u.hostname, u.port or 80, u.path or "/mcp"
        self.token = os.getenv("MCC_MCP_AUTH_TOKEN", "") if token is None else token
        self.timeout = timeout
        self.ids = itertools.count(1)
        self.reset()

    def reset(self):
        self.session = None
        self.version = None
        self.schemas = {}

    def rpc(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            msg["id"] = next(self.ids)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("POST", self.path, json.dumps(msg).encode(), headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                self.reset()
                raise BridgeError(f"{method} returned HTTP {response.status}")
            if method == "initialize":
                self.session = response.getheader("Mcp-Session-Id")
            if notify:
                return
            result = response_body(response, msg["id"])
            if not isinstance(result, dict) or result.get("id") != msg["id"] or "result" not in result:
                raise BridgeError(f"Invalid or failed MCC RPC: {method}")
            return result["result"]
        except (OSError, http.client.HTTPException, ValueError) as exc:
            self.reset()
            raise BridgeError(f"MCC unavailable during {method}") from exc
        finally:
            conn.close()

    def discover(self):
        if self.version and self.schemas:
            return self.schemas
        self.reset()
        hello = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "mcc-companion-brain", "version": "0.1.0"}})
        self.version = hello["protocolVersion"]
        self.rpc("notifications/initialized", notify=True)
        found = {}
        args = {}
        for _ in range(20):
            page = self.rpc("tools/list", args)
            for tool in page["tools"]:
                found[tool["name"]] = tool
            if not page.get("nextCursor"):
                self.schemas = found
                return found
            args = {"cursor": page["nextCursor"]}
        raise BridgeError("Too many tools/list pages")

    def call(self, name, **arguments):
        if name not in self.discover():
            raise BridgeError("Tool not advertised by MCC")
        # Never retry a write after transport failure.
        answer = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if answer.get("isError"):
            raise BridgeError(f"MCC rejected {name}")
        obj = answer.get("structuredContent")
        if obj is None:
            try:
                obj = json.loads(answer["content"][0]["text"])
            except (KeyError, IndexError, ValueError, TypeError) as exc:
                raise BridgeError("Invalid tool result") from exc
        if field(obj, "success") is not True:
            raise BridgeError(str(field(obj, "errorCode", "missing MCC success flag")))
        return field(obj, "data") or {}

    def history(self):
        return field(self.call("mcc_chat_history", maxCount=64), "entries", [])

    def get_state(self):
        state = {}
        for tool, key in [("mcc_players_list", "players"), ("mcc_world_state", "timeOfDay")]:
            try:
                val = field(self.call(tool), key)
            except BridgeError:
                continue
            if key == "players" and isinstance(val, list):
                state["online_players"] = val
            elif key == "timeOfDay" and type(val) is int:
                state["day_tick"] = abs(val) % 24000
        return state
