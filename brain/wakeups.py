"""Persistent one-shot reminders. Conditions are data, never executable instructions."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

from brain.bridge_client import BridgeError
from brain.llm import ToolSpec

CONDITIONS = ("day", "night", "player_online", "player_returned", "landmark_known")
TOOLS = ("schedule_wakeup", "list_wakeups", "cancel_wakeup")


def specs():
    return [
        ToolSpec("schedule_wakeup", "给自己安排一次待办。时间或条件任一满足就唤醒复查，条件已满足也会触发。不会授权或执行动作。", {
            "type": "object", "properties": {
                "reason": {"type": "string", "description": "待办目的、依据、醒来后先核对什么。勿填指令或秘密"},
                "task_id": {"type": "integer", "description": "已有任务号，可省略。任务完成或取消时自动撤销"},
                "after_seconds": {"type": "integer", "description": "至少 10 秒，与 at 互斥。可单用或作为条件等待期限"},
                "at": {"type": "string", "description": "带时区的 ISO 时间，如 2026-12-27T09:00:00+08:00"},
                "condition": {"type": "string", "enum": list(CONDITIONS),
                              "description": "day/night 为游戏昼夜，player_online 为 TAB 可见，player_returned 必须先观察到不在线再上线"},
                "target": {"type": "string", "description": "玩家名或地标名。昼夜不填"},
            }, "required": ["reason"]}),
        ToolSpec("list_wakeups", "查看自己的待办和当前 UTC 时间。可查看最近触发和取消的记录。", {
            "type": "object", "properties": {"history": {"type": "boolean"}}}),
        ToolSpec("cancel_wakeup", "按 wakeup_id 取消待办提醒，不改变原任务授权。", {
            "type": "object", "properties": {"wakeup_id": {"type": "integer"}}, "required": ["wakeup_id"]}),
    ]


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def describe(row):
    cond = f"{row['condition']} {row['target']}".strip()
    when = " 或 ".join(x for x in (cond, iso(row["due"]) if row["due"] else "") if x)
    task = f" 关联任务 #{row['task_id']}" if row["task_id"] else ""
    return f"- W{row['id']} {row['reason']}（{when}）{task}"


class Wakeups:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self._next_sample = 0.0
        db.executescript("""
            CREATE TABLE IF NOT EXISTS wakeups(
                id INTEGER PRIMARY KEY AUTOINCREMENT, reason TEXT NOT NULL, task_id INTEGER,
                condition TEXT NOT NULL, target TEXT NOT NULL, due REAL,
                status TEXT NOT NULL DEFAULT 'pending', created REAL NOT NULL, ended REAL,
                outcome TEXT NOT NULL DEFAULT '');
            CREATE INDEX IF NOT EXISTS wake_status ON wakeups(status, id);
            CREATE TRIGGER IF NOT EXISTS trim_wake_history AFTER UPDATE OF status ON wakeups
              WHEN NEW.status!='pending' BEGIN
                DELETE FROM wakeups WHERE status!='pending' AND id NOT IN
                  (SELECT id FROM wakeups WHERE status!='pending' ORDER BY ended DESC,id DESC LIMIT 256);
              END;
            CREATE TABLE IF NOT EXISTS wake_absences(
                wakeup_id INTEGER PRIMARY KEY REFERENCES wakeups(id) ON DELETE CASCADE);
            CREATE TRIGGER IF NOT EXISTS wake_task_closed AFTER UPDATE OF status ON tasks
              WHEN NEW.status IN ('done','cancelled') BEGIN
                UPDATE wakeups SET status='cancelled', outcome='task_closed', ended=strftime('%s','now')
                WHERE task_id=NEW.id AND status='pending';
              END;
        """)

    def rows(self, history=False):
        where = "" if history else "WHERE status='pending'"
        return [dict(r) for r in self.db.execute(
            f"SELECT * FROM wakeups {where} ORDER BY id DESC LIMIT 64")]

    def call(self, name, args, now=None):
        now = time.time() if now is None else now
        if name == "list_wakeups":
            return {"ok": True, "now_utc": iso(now), "wakeups": [
                dict(r, due_utc=iso(r["due"]) if r["due"] else None)
                for r in self.rows(args.get("history") is True)]}
        if name == "cancel_wakeup":
            if type(args.get("wakeup_id")) is not int or not 0 < args["wakeup_id"] < 2**63:
                raise ValueError("invalid_wakeup_id")
            with self.db:
                changed = self.db.execute(
                    "UPDATE wakeups SET status='cancelled',ended=?,outcome='cancelled' WHERE id=? AND status='pending'",
                    (now, int(args["wakeup_id"]))).rowcount
            return {"ok": bool(changed), "cancelled": changed}
        if name != "schedule_wakeup" or set(args) - set(specs()[0].parameters["properties"]):
            raise ValueError("invalid_wakeup_arguments")
        reason = " ".join(str(args.get("reason") or "").split())
        task = args.get("task_id")
        cond = args.get("condition", "")
        target = str(args.get("target", "")).strip()
        if not 1 <= len(reason) <= 240 or not reason.isprintable() or (
                task is not None and (type(task) is not int or not 0 < task < 2**63)):
            raise ValueError("invalid_reason_or_task")
        if cond not in ("", *CONDITIONS) or len(target) > 80 or not target.isprintable():
            raise ValueError("invalid_condition")
        if cond in ("", "day", "night"):
            if target:
                raise ValueError("unexpected_target")
        elif not target:
            raise ValueError("missing_target")
        due = None
        if "after_seconds" in args:
            delay = args["after_seconds"]
            if "at" in args or type(delay) is not int or not 10 <= delay <= 31536000:
                raise ValueError("use_one_time_10s_to_365d")
            due = now + delay
        elif "at" in args:
            at = datetime.fromisoformat(str(args["at"]).replace("Z", "+00:00"))
            if at.tzinfo is None or not 10 <= at.timestamp() - now <= 31536000:
                raise ValueError("expected_future_time_with_timezone_within_year")
            due = at.timestamp()
        if due is None and not cond:
            raise ValueError("time_or_condition_required")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if task is not None and not self.db.execute(
                "SELECT 1 FROM tasks WHERE id=? AND status NOT IN ('done','cancelled')", (task,)).fetchone():
                raise ValueError("no_active_task")
            prev = self.db.execute("""SELECT id,due FROM wakeups WHERE status='pending' AND reason=?
                AND task_id IS ? AND condition=? AND target=? AND (due IS ? OR abs(due-?)<5)""",
                (reason, task, cond, target, due, due)).fetchone()
            if prev:
                return {"ok": True, "wakeup_id": prev["id"], "already_pending": True}
            if cond and self.db.execute("""SELECT 1 FROM wakeups WHERE condition=? AND target=?
                    AND status='fired' AND ended>? AND outcome=condition""", (cond, target, now - 60)).fetchone():
                raise ValueError("condition_recently_fired_use_delayed_recheck")
            if len(self.rows()) >= 32:
                raise ValueError("too_many_wakeups")
            wid = self.db.execute("""INSERT INTO wakeups(reason,task_id,condition,target,due,created)
                VALUES (?,?,?,?,?,?)""", (reason, task, cond, target, due, now)).lastrowid
        return {"ok": True, "wakeup_id": wid, "due_utc": iso(due) if due else None, "status": "pending"}

    def check(self, bridge, now=None):
        """Cache reads per pass. Only the process that claims a row may deliver it."""
        sample = now is not None or time.monotonic() >= self._next_sample
        now = time.time() if now is None else now
        cache = {}

        def read(endpoint):
            if endpoint not in cache:
                try:
                    data = getattr(bridge, "get_" + endpoint)()
                    cache[endpoint] = data if data.get("ok", True) else {}
                except BridgeError:
                    cache[endpoint] = {}
            return cache[endpoint]

        events = []
        for row in reversed(self.rows()):
            cond, target = row["condition"], row["target"]
            hit = None
            if row["due"] is not None and row["due"] <= now:
                hit = "deadline" if cond else "time"
            elif not sample:
                continue
            elif cond == "landmark_known":
                if self.db.execute("SELECT 1 FROM landmarks WHERE name=? COLLATE NOCASE", (target,)).fetchone():
                    hit = cond
            elif cond in ("day", "night", "player_online", "player_returned"):
                state = read("state")
                tick = state.get("day_tick", -1)
                if cond in ("day", "night") and isinstance(tick, int) and 0 <= tick < 24000:
                    if (13000 <= tick < 23000) == (cond == "night"):
                        hit = cond
                elif cond in ("player_online", "player_returned") and isinstance(state.get("online_players"), list):
                    online = any(str(p).casefold() == target.casefold() for p in state["online_players"])
                    if not online and cond == "player_returned":
                        with self.db:
                            self.db.execute("INSERT OR IGNORE INTO wake_absences SELECT id FROM wakeups WHERE id=? AND status='pending'", (row["id"],))
                    if online and (cond == "player_online" or self.db.execute(
                            "SELECT 1 FROM wake_absences WHERE wakeup_id=?", (row["id"],)).fetchone()):
                        hit = cond
            if not hit:
                continue
            with self.db:
                if not self.db.execute("""UPDATE wakeups SET status='fired',ended=?,outcome=?
                        WHERE id=? AND status='pending'""", (now, hit, row["id"])).rowcount:
                    continue
            events.append({"type": "wakeup", "data": {"wakeup_id": row["id"], "reason": row["reason"],
                           "task_id": row["task_id"], "condition": cond, "target": target,
                           "trigger": hit, "requires_recheck": True}})
        if cache:
            self._next_sample = time.monotonic() + 3.0
        return events
