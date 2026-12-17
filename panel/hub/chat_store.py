#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""家庭聊天存储：SQLite + 语音文件（存放在 HAOS 加载项 /data/chat）

设备端和 Web 聊天页都通过 HTTP API 读写这里，设备本地不保存聊天历史。
"""
import os
import sqlite3
import threading
import time
import uuid

MAX_TEXT_LEN = 2000
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_LIST_LIMIT = 100

MIME_EXT = (
    ("audio/webm", ".webm"),
    ("audio/ogg", ".ogg"),
    ("audio/opus", ".opus"),
    ("audio/amr", ".amr"),
    ("audio/wav", ".wav"),
    ("audio/x-wav", ".wav"),
    ("audio/mp4", ".m4a"),
    ("audio/m4a", ".m4a"),
    ("audio/aac", ".aac"),
    ("audio/mpeg", ".mp3"),
    ("image/jpeg", ".jpg"),
    ("image/png", ".png"),
)


def _default_data_dir():
    env = os.environ.get("XCLOCK_CHAT_DIR") or os.environ.get("CHAT_DATA_DIR")
    if env:
        return env
    if os.path.isdir("/data"):
        return os.path.join("/data", "chat")
    return os.path.join(os.path.expanduser("~"), ".xiaozhi-console-chat")


def guess_ext(mime):
    m = (mime or "").split(";")[0].strip().lower()
    for prefix, ext in MIME_EXT:
        if m.startswith(prefix):
            return ext
    return ".bin"


class ChatStore:
    def __init__(self, data_dir=None):
        self.data_dir = data_dir or _default_data_dir()
        self.audio_dir = os.path.join(self.data_dir, "audio")
        os.makedirs(self.audio_dir, exist_ok=True)
        self.db_path = os.path.join(self.data_dir, "chat.db")
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    side TEXT NOT NULL DEFAULT 'phone',
                    sender_name TEXT NOT NULL DEFAULT '',
                    type TEXT NOT NULL DEFAULT 'text',
                    text TEXT NOT NULL DEFAULT '',
                    audio_file TEXT NOT NULL DEFAULT '',
                    audio_mime TEXT NOT NULL DEFAULT '',
                    duration REAL NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    read_at INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_id ON messages(id)"
            )
            conn.commit()

    def _row_to_msg(self, row):
        msg = {
            "id": row["id"],
            "side": row["side"],
            "sender_name": row["sender_name"] or ("设备" if row["side"] == "device" else "家人"),
            "type": row["type"],
            "text": row["text"] or "",
            "duration": row["duration"] or 0,
            "created_at": row["created_at"],
            "read_at": row["read_at"] or 0,
        }
        if row["type"] == "voice" and row["audio_file"]:
            msg["audio_url"] = "/api/chat/audio/%d" % row["id"]
            msg["audio_mime"] = row["audio_mime"] or "application/octet-stream"
        return msg

    def add_text(self, text, side="phone", sender_name=""):
        text = (text or "").strip()
        if not text:
            raise ValueError("text required")
        if len(text) > MAX_TEXT_LEN:
            text = text[:MAX_TEXT_LEN]
        side = self._normalize_side(side)
        sender_name = (sender_name or "").strip()[:40] or ("设备" if side == "device" else "家人")
        now = int(time.time())
        with self._cond:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO messages(side,sender_name,type,text,created_at) VALUES(?,?,?,?,?)",
                    (side, sender_name, "text", text, now),
                )
                msg_id = cur.lastrowid
                conn.commit()
                row = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
            self._cond.notify_all()
        return self._row_to_msg(row)

    def add_voice(self, data, mime="application/octet-stream", duration=0.0,
                  side="phone", sender_name=""):
        if not data:
            raise ValueError("audio data required")
        if len(data) > MAX_AUDIO_BYTES:
            raise ValueError("audio too large")
        side = self._normalize_side(side)
        sender_name = (sender_name or "").strip()[:40] or ("设备" if side == "device" else "家人")
        mime = (mime or "application/octet-stream").split(";")[0].strip() or "application/octet-stream"
        try:
            duration = max(0.0, min(600.0, float(duration or 0)))
        except Exception:
            duration = 0.0
        fname = uuid.uuid4().hex + guess_ext(mime)
        fpath = os.path.join(self.audio_dir, fname)
        with open(fpath, "wb") as f:
            f.write(data)
        now = int(time.time())
        try:
            with self._cond:
                with self._connect() as conn:
                    cur = conn.execute(
                        "INSERT INTO messages(side,sender_name,type,audio_file,audio_mime,duration,created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (side, sender_name, "voice", fname, mime, duration, now),
                    )
                    msg_id = cur.lastrowid
                    conn.commit()
                    row = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
                self._cond.notify_all()
        except Exception:
            try:
                os.remove(fpath)
            except OSError:
                pass
            raise
        return self._row_to_msg(row)

    @staticmethod
    def _normalize_side(side):
        return "device" if str(side or "").strip().lower() == "device" else "phone"

    @staticmethod
    def _parse_int(v, default=None):
        try:
            return int(v)
        except Exception:
            return default

    def list_messages(self, limit=30, before=None, after=None):
        limit = max(1, min(MAX_LIST_LIMIT, self._parse_int(limit, 30) or 30))
        before = self._parse_int(before)
        after = self._parse_int(after)
        with self._connect() as conn:
            if after is not None:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (after, limit),
                ).fetchall()
            elif before is not None:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE id < ? ORDER BY id DESC LIMIT ?",
                    (before, limit),
                ).fetchall()
                rows = list(reversed(rows))
            else:
                rows = conn.execute(
                    "SELECT * FROM messages ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                rows = list(reversed(rows))
        return [self._row_to_msg(r) for r in rows]

    def get_audio(self, msg_id):
        msg_id = self._parse_int(msg_id)
        if msg_id is None:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT audio_file,audio_mime FROM messages WHERE id=? AND type='voice'",
                (msg_id,),
            ).fetchone()
        if not row or not row["audio_file"]:
            return None
        name = os.path.basename(row["audio_file"])
        path = os.path.join(self.audio_dir, name)
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            data = f.read()
        return data, row["audio_mime"] or "application/octet-stream"

    def mark_read(self, up_to, reader="phone"):
        up_to = self._parse_int(up_to)
        if up_to is None:
            return 0
        reader = self._normalize_side(reader)
        now = int(time.time())
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE messages SET read_at=? WHERE id<=? AND side!=? AND read_at=0",
                (now, up_to, reader),
            )
            conn.commit()
            return cur.rowcount

    def wait_messages(self, after=0, timeout=20.0, limit=50):
        after = self._parse_int(after, 0) or 0
        try:
            timeout = max(0.0, min(25.0, float(timeout)))
        except Exception:
            timeout = 20.0
        deadline = time.time() + timeout
        with self._cond:
            while True:
                msgs = self.list_messages(limit=limit, after=after)
                if msgs:
                    return msgs
                remain = deadline - time.time()
                if remain <= 0:
                    return []
                self._cond.wait(timeout=min(remain, 0.5))

    def stats(self):
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            unread_phone = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE side='device' AND read_at=0"
            ).fetchone()[0]
            unread_device = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE side='phone' AND read_at=0"
            ).fetchone()[0]
        return {
            "total": total,
            "unread_phone": unread_phone,
            "unread_device": unread_device,
            "data_dir": self.data_dir,
        }
