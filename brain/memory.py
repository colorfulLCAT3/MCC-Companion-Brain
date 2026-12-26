"""Layered SQLite + Markdown memory for MCC Companion (landmarks, chests, proposals vs authorized tasks)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from brain.wakeups import Wakeups, describe

VALID_TASK_STATUSES = ("proposal", "authorized", "in_progress", "done", "cancelled")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class MemoryStore:
    """Persistent teammate memory with explicit proposal-vs-authorization tracking."""

    def __init__(self, directory: Path, mirror_notes_path: Path | None = None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.db_path = self.directory / "memory.db"
        self.notes_path = self.directory / "notes.md"
        self.mirror_notes_path = Path(mirror_notes_path) if mirror_notes_path is not None else None
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()
        self.wakeups = Wakeups(self._conn)

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS landmarks (
                name TEXT PRIMARY KEY,
                dimension INTEGER NOT NULL,
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                z INTEGER NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chest_snapshots (
                pos_key TEXT PRIMARY KEY,
                dimension INTEGER NOT NULL,
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                z INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                items_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                proposed_by TEXT NOT NULL DEFAULT '',
                authorized_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS episodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_utc TEXT NOT NULL,
                kind TEXT NOT NULL,
                speaker TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    # --- Landmarks ---
    def save_landmark(self, name: str, dimension: int, x: int, y: int, z: int, note: str = "") -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Landmark name cannot be empty.")
        now = _utc_now()
        self._conn.execute(
            """
            INSERT INTO landmarks (name, dimension, x, y, z, note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                dimension = excluded.dimension,
                x = excluded.x,
                y = excluded.y,
                z = excluded.z,
                note = excluded.note,
                updated_at = excluded.updated_at
            """,
            (clean_name, int(dimension), int(x), int(y), int(z), note.strip(), now),
        )
        self._conn.commit()
        self.export_markdown()
        return {"name": clean_name, "dimension": int(dimension), "x": int(x), "y": int(y), "z": int(z), "note": note.strip()}

    def get_landmark(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM landmarks WHERE lower(name) = lower(?)", (name.strip(),)
        ).fetchone()
        return dict(row) if row else None

    def list_landmarks(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM landmarks ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]

    # --- Chest Snapshots ---
    def save_chest_snapshot(
        self,
        dimension: int,
        x: int,
        y: int,
        z: int,
        title: str,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        pos_key = f"{int(dimension)}:{int(x)},{int(y)},{int(z)}"
        compact_items = [
            {
                "slot": it.get("slot"),
                "label": it.get("label") or it.get("display_name") or it.get("registry_name"),
                "registry_name": it.get("registry_name"),
                "damage": it.get("damage"),
                "count": it.get("count"),
            }
            for it in items
        ]
        now = _utc_now()
        self._conn.execute(
            """
            INSERT INTO chest_snapshots (pos_key, dimension, x, y, z, title, items_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(pos_key) DO UPDATE SET
                title = excluded.title,
                items_json = excluded.items_json,
                updated_at = excluded.updated_at
            """,
            (pos_key, int(dimension), int(x), int(y), int(z), title.strip(), json.dumps(compact_items, ensure_ascii=False), now),
        )
        self._conn.commit()
        self.export_markdown()
        return {"pos_key": pos_key, "item_count": len(compact_items)}

    def search_chests(self, query: str) -> list[dict[str, Any]]:
        q = query.strip().lower()
        rows = self._conn.execute("SELECT * FROM chest_snapshots ORDER BY updated_at DESC").fetchall()
        matches: list[dict[str, Any]] = []
        for row in rows:
            items = json.loads(row["items_json"])
            hit_items = [
                it for it in items
                if not q
                or q in str(it.get("label", "")).lower()
                or q in str(it.get("registry_name", "")).lower()
            ]
            if hit_items or not q:
                matches.append(
                    {
                        "dimension": row["dimension"],
                        "x": row["x"],
                        "y": row["y"],
                        "z": row["z"],
                        "title": row["title"],
                        "updated_at": row["updated_at"],
                        "items": hit_items,
                    }
                )
        return matches

    # --- Tasks / Commitments (Proposal vs Authorization) ---
    def add_task(
        self,
        title: str,
        detail: str = "",
        status: str = "proposal",
        proposed_by: str = "",
        authorized_by: str = "",
    ) -> dict[str, Any]:
        if status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status: {status}")
        if status in ("authorized", "in_progress") and not authorized_by:
            raise ValueError("Authorized or in_progress task must record authorized_by.")
        now = _utc_now()
        cur = self._conn.execute(
            """
            INSERT INTO tasks (title, detail, status, proposed_by, authorized_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title.strip(), detail.strip(), status, proposed_by.strip(), authorized_by.strip(), now, now),
        )
        self._conn.commit()
        self.export_markdown()
        return self.get_task(int(cur.lastrowid)) or {}

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
        return dict(row) if row else None

    def update_task_status(
        self,
        task_id: int,
        status: str,
        authorized_by: str | None = None,
        detail_append: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status: {status}")
        existing = self.get_task(task_id)
        if not existing:
            return None
        auth = authorized_by.strip() if authorized_by else existing["authorized_by"]
        if status in ("authorized", "in_progress") and not auth:
            raise ValueError("Cannot authorize task without authorized_by.")
        detail = existing["detail"]
        if detail_append:
            detail = f"{detail}\n{detail_append.strip()}".strip()
        now = _utc_now()
        self._conn.execute(
            "UPDATE tasks SET status = ?, authorized_by = ?, detail = ?, updated_at = ? WHERE id = ?",
            (status, auth, detail, now, int(task_id)),
        )
        self._conn.commit()
        self.export_markdown()
        return self.get_task(task_id)

    def list_tasks(self, include_closed: bool = False) -> list[dict[str, Any]]:
        if include_closed:
            rows = self._conn.execute("SELECT * FROM tasks ORDER BY id DESC").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE status IN ('proposal', 'authorized', 'in_progress') ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Episodes ---
    def check_wakeups(self, bridge, now=None):
        events = self.wakeups.check(bridge, now)
        if events:
            self.export_markdown()
        return events

    def add_episode(self, kind: str, speaker: str, content: str) -> None:
        self._conn.execute(
            "INSERT INTO episodes (ts_utc, kind, speaker, content) VALUES (?, ?, ?, ?)",
            (_utc_now(), kind.strip(), speaker.strip(), content.strip()[:500]),
        )
        # Keep table bounded to last 500 episodes.
        self._conn.execute(
            "DELETE FROM episodes WHERE id NOT IN (SELECT id FROM episodes ORDER BY id DESC LIMIT 500)"
        )
        self._conn.commit()

    def recent_episodes(self, limit: int = 12) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM episodes ORDER BY id DESC LIMIT ?", (max(1, min(50, int(limit))),)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- Prompt & Markdown Views ---
    def build_context_summary(self) -> str:
        lines: list[str] = []
        pending = self.wakeups.rows()
        if pending:
            lines.append("自主待办（提醒不授予行动权限）")
            lines.extend(describe(row) for row in pending[:10])
        landmarks = self.list_landmarks()[:12]
        if landmarks:
            lines.append("已知地标:")
            for lm in landmarks:
                note = f" ({lm['note']})" if lm["note"] else ""
                lines.append(f"- {lm['name']}: dim={lm['dimension']} ({lm['x']}, {lm['y']}, {lm['z']}){note}")

        tasks = self.list_tasks(include_closed=False)[:12]
        if tasks:
            lines.append("当前约定与任务（严格区分 proposal 提议 与 authorized 已授权）:")
            for t in tasks:
                auth = f", 授权人={t['authorized_by']}" if t["authorized_by"] else ""
                detail = f" - {t['detail']}" if t["detail"] else ""
                lines.append(f"- #{t['id']} [{t['status']}] {t['title']}{auth}{detail}")

        chests = self.search_chests("")[:6]
        if chests:
            lines.append("最近看过的箱子记录:")
            for ch in chests:
                top = ", ".join(f"{it.get('label')}x{it.get('count')}" for it in ch["items"][:8])
                more = f" 等{len(ch['items'])}格" if len(ch["items"]) > 8 else ""
                lines.append(f"- ({ch['x']},{ch['y']},{ch['z']}) [{ch['title'] or '箱子'}]: {top or '空'}{more}")

        recent = self.recent_episodes(limit=10)
        if recent:
            lines.append("最近对话/事件:")
            for ep in recent:
                who = f"{ep['speaker']}: " if ep["speaker"] else ""
                lines.append(f"- [{ep['kind']}] {who}{ep['content']}")

        return "\n".join(lines) if lines else "暂无持久化记忆。"

    def export_markdown(self) -> None:
        lines = ["# MCC Companion 记忆笔记", f"_更新时间 (UTC): {_utc_now()}_", ""]

        lines.append("## 约定与任务")
        tasks = self.list_tasks(include_closed=True)[:30]
        if not tasks:
            lines.append("- （暂无）")
        for t in tasks:
            auth = f" | 授权: {t['authorized_by']}" if t["authorized_by"] else ""
            prop = f" | 提出: {t['proposed_by']}" if t["proposed_by"] else ""
            lines.append(f"- **#{t['id']} [{t['status']}]** {t['title']}{prop}{auth}")
            if t["detail"]:
                lines.append(f"  - {t['detail']}")
        lines.append("")

        lines.append("## 自主待办（UTC，触发仅提醒）")
        lines.extend([describe(row) for row in self.wakeups.rows()] or ["- （暂无）"])
        lines.append("")
        lines.append("## 地标")
        landmarks = self.list_landmarks()
        if not landmarks:
            lines.append("- （暂无）")
        for lm in landmarks:
            note = f" - {lm['note']}" if lm["note"] else ""
            lines.append(f"- **{lm['name']}**: dim={lm['dimension']} `({lm['x']}, {lm['y']}, {lm['z']})`{note}")
        lines.append("")

        lines.append("## 箱子盘点")
        chests = self.search_chests("")
        if not chests:
            lines.append("- （暂无）")
        for ch in chests:
            lines.append(f"- **({ch['x']}, {ch['y']}, {ch['z']})** {ch['title'] or '箱子'} ({ch['updated_at']})")
            for it in ch["items"]:
                lines.append(f"  - Slot {it.get('slot')}: {it.get('label')} x{it.get('count')}")
        lines.append("")

        content = "\n".join(lines) + "\n"
        self.notes_path.write_text(content, encoding="utf-8")
        if self.mirror_notes_path is not None:
            try:
                self.mirror_notes_path.parent.mkdir(parents=True, exist_ok=True)
                self.mirror_notes_path.write_text(content, encoding="utf-8")
            except OSError:
                pass
