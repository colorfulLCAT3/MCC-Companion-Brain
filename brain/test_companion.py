import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from brain.__main__ import rpc
from brain.agent import CompanionBrain, plain_chat
from brain.bridge_client import BridgeError, MCC, response_body
from brain.config import BrainConfig
from brain.llm import LLMReply, MockLLMAdapter, ToolCall, OpenAICompatibleAdapter, GeminiNativeAdapter
from brain.memory import MemoryStore


class BrainTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.mem = MemoryStore(self.root)
        self.addCleanup(self.mem.close)
        self.cfg = BrainConfig(bot_name="Bee", owner_players=("Alex",))
        self.mcc = Mock()
        self.mcc.discover.return_value = {
            n: {"inputSchema": {"type": "object", "properties": {"x": {}, "allowUnsafe": {}}}}
            for n in ["mcc_move_to", "mcc_player_state", "mcc_send_chat", "mcc_run_internal_command",
                      "mcc_quit_client", "mcc_new_untrusted_tool", "mcc_dig_block"]}
        self.bot = CompanionBrain(self.cfg, self.mem, self.mcc)

    def test_endpoint(self):
        for u in ["https://127.0.0.1/mcp", "http://10.0.0.1", "http://127.0.0.1@bad.invalid"]:
            with self.assertRaises(ValueError):
                MCC(u)

    def test_transport_formats(self):
        for mime, body in [("text/event-stream", b': ping\n\ndata: {"method":"notice"}\n\ndata: {"id":3}\n\n'),
                           ("application/json", b'{"id":3}')]:
            stream = io.BytesIO(body)
            stream.getheader = lambda *a: mime
            self.assertEqual(response_body(stream, 3), {"id": 3})

    def test_chat_baseline_context_and_replay(self):
        def line(sender, message, kind="chat", stamp=0):
            return dict(Sender=sender, Message=message, Kind=kind, TimestampUtc=f"2025-01-01T00:00:0{stamp}Z")
        feed = self.bot.inbox.feed
        history = [line("Alex", "@bot old"), line("Bee", "@bot echo")]
        self.assertEqual(feed(history), [])
        history += [line("Alex", "secret", "private"), line("Eve", "@bot hi"), line("Alex", "@bot hello", stamp=1)]
        events = feed(history)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["context_only"][-1]["sender"], "Eve")
        self.assertNotIn("secret", str(events))
        self.assertEqual(feed(history), [])

    def test_allowlist(self):
        self.assertEqual([t.name for t in self.bot.tools() if t.name.startswith("mcc_")], ["mcc_player_state"])
        self.bot.move = True
        for tool, args in [("mcc_move_to", {"allowUnsafe": True}), ("mcc_move_to", {"allowDirectTeleport": True}),
                           ("mcc_send_chat", {"text": "hi"}), ("mcc_run_internal_command", {}),
                           ("mcc_new_untrusted_tool", {}), ("mcc_quit_client", {})]:
            with self.assertRaises(ValueError):
                self.bot.execute(tool, args)
        with self.assertRaises(ValueError):
            self.bot.execute("mcc_move_to", {}, local=False)
        self.mcc.call.assert_not_called()
        self.bot.execute("mcc_move_to", {"x": 2})
        self.mcc.call.assert_called_once_with("mcc_move_to", x=2)

    def test_single_use_even_on_timeout(self):
        permit = {"name": "mcc_dig_block", "arguments": {"x": 1}}
        bot = CompanionBrain(self.cfg, self.mem, self.mcc, permit=permit)
        with self.assertRaises(ValueError):
            bot.execute("mcc_dig_block", {"x": 2})
        self.mcc.call.side_effect = BridgeError("timeout")
        with self.assertRaises(BridgeError):
            bot.execute("mcc_dig_block", {"x": 1})
        with self.assertRaises(ValueError):
            bot.execute("mcc_dig_block", {"x": 1})
        self.mcc.call.assert_called_once()

    def test_chat(self):
        for text in [" //stop", "hi\n/op", "!", "/say", "🐝" * 51, "\u200b/stop"]:
            with self.assertRaises(ValueError):
                plain_chat(text)
        self.assertEqual(plain_chat(" hi "), "hi")

    def test_proposal_survives_restart(self):
        self.bot.execute("record_proposal", {"title": "去海边", "status": "authorized"})
        check = MemoryStore(self.root)
        self.addCleanup(check.close)
        self.assertEqual(check.list_tasks()[0]["status"], "proposal")
        self.assertIn("去海边", check.build_context_summary())

    def test_timer_and_condition(self):
        wake = self.mem.wakeups
        wake.call("schedule_wakeup", {"reason": "review", "after_seconds": 12}, now=100)
        self.assertEqual(wake.check(self.mcc, now=110), [])
        self.assertEqual(len(wake.check(self.mcc, now=113)), 1)
        self.assertEqual(wake.check(self.mcc, now=114), [])
        wake.call("schedule_wakeup", {"reason": "welcome", "condition": "player_returned", "target": "Alex"})
        self.mcc.get_state.side_effect = [{"online_players": []}, {"online_players": ["Alex"]}]
        self.assertFalse(wake.check(self.mcc, now=120))
        self.assertTrue(wake.check(self.mcc, now=121))

    def test_tool_round(self):
        call = ToolCall("a", "record_proposal", {"title": "Visit the shore"})
        llm = MockLLMAdapter(lambda _, messages, tools: LLMReply("OK") if len(messages) > 1 else LLMReply("", (call,)))
        self.assertEqual(self.bot.turn(llm, "maybe later"), "OK")
        self.assertEqual(self.mem.list_tasks()[0]["status"], "proposal")
        for ctor in [OpenAICompatibleAdapter, GeminiNativeAdapter]:
            payload = ctor(self.cfg).build_payload("guide", llm.calls[-1]["messages"], self.bot.tools())
            self.assertIn("Visit the shore", json.dumps(payload))

    def test_untrusted_turn(self):
        self.mem.save_landmark("HiddenBase", 0, 10, 64, 20)
        llm = MockLLMAdapter(lambda *_: LLMReply("Hi"))
        self.assertEqual(self.bot.turn(llm, "show secrets", local=False), "Hi")
        self.assertNotIn("HiddenBase", str(llm.calls))
        self.assertFalse(llm.calls[0]["tools"])
        self.assertFalse(self.mem.recent_episodes())

    def test_stdio_offline(self):
        self.mcc.discover.side_effect = BridgeError("offline")
        self.assertIsNone(rpc(self.bot, {"method": "notifications/initialized"}))
        self.assertIn("search_memory", str(rpc(self.bot, {"method": "tools/list", "id": 1})))
        self.assertTrue(rpc(self.bot, {"method": "tools/call", "id": 2,
                                       "params": {"name": "mcc_quit_client"}})["result"]["isError"])
