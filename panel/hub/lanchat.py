# -*- coding: utf-8 -*-
"""局域网多智伴微聊中心（运行在小智控制台 / HA 加载项内）

设备端 wxbridge 作为客户端：
  POST /api/lanchat/send?device=...&name=...&type=text|voice&local=...&ts=...
       body = UTF-8 文本或 AMR 原始字节
  GET  /api/lanchat/pull?since=<id>&device=<id>
       返回按行协议（首行 NEXT <last_id>，之后每条消息一行，字段 base64 编码）
  GET  /api/lanchat/file/<id>
       下载语音文件原始字节
  GET  /api/lanchat/ping
"""
import base64
import json
import os
import threading
import time
from urllib.parse import parse_qs, urlparse

DATA_DIR = os.environ.get("XIAOZHI_LANCHAT_DIR", "").strip()
if not DATA_DIR:
    DATA_DIR = "/data/lanchat" if os.path.isdir("/data") else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "lanchat_data")
FILES_DIR = os.path.join(DATA_DIR, "files")
STORE_PATH = os.path.join(DATA_DIR, "messages.json")
LOCK = threading.Lock()
MESSAGES = []
NEXT_ID = 1
DEDUPE = {}
MAX_MESSAGES = 2000
LOADED = False


def _ensure_dirs():
    try:
        os.makedirs(FILES_DIR, exist_ok=True)
    except Exception:
        pass


def _load_locked():
    global LOADED, NEXT_ID
    if LOADED:
        return
    LOADED = True
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            obj = json.load(f)
        msgs = obj.get("messages") if isinstance(obj, dict) else []
        if isinstance(msgs, list):
            MESSAGES[:] = [m for m in msgs if isinstance(m, dict) and isinstance(m.get("id"), int)]
            MESSAGES.sort(key=lambda m: m["id"])
        nid = obj.get("next_id") if isinstance(obj, dict) else 1
        NEXT_ID = max(1, int(nid or 1), (MESSAGES[-1]["id"] + 1) if MESSAGES else 1)
        DEDUPE.clear()
        for m in MESSAGES:
            key = (str(m.get("origin_device") or ""), str(m.get("local_name") or ""))
            if key[0] and key[1]:
                DEDUPE[key] = m["id"]
    except Exception:
        MESSAGES[:] = []
        NEXT_ID = 1
        DEDUPE.clear()


def stats():
    with LOCK:
        _load_locked()
        return {"messages": len(MESSAGES), "next_id": NEXT_ID}


def _save_locked():
    try:
        _ensure_dirs()
        tmp = STORE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"next_id": NEXT_ID, "messages": MESSAGES}, f, ensure_ascii=False)
        os.replace(tmp, STORE_PATH)
    except Exception:
        pass


def _prune_locked():
    while len(MESSAGES) > MAX_MESSAGES:
        old = MESSAGES.pop(0)
        key = (str(old.get("origin_device") or ""), str(old.get("local_name") or ""))
        if DEDUPE.get(key) == old["id"]:
            DEDUPE.pop(key, None)
        fn = old.get("file")
        if fn:
            try:
                os.remove(os.path.join(FILES_DIR, os.path.basename(str(fn))))
            except Exception:
                pass


def _b64(data):
    if data is None:
        return ""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return base64.b64encode(data).decode("ascii")


def _send_bytes(handler, code, ctype, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.send_header("Access-Control-Allow-Origin", "*")
        handler.end_headers()
        handler.wfile.write(data)
        try:
            handler.close_connection = True
        except Exception:
            pass
    except Exception:
        pass


def _send_json(handler, code, obj):
    _send_bytes(handler, code, "application/json; charset=utf-8",
                json.dumps(obj, ensure_ascii=False))


def handle_get(handler, parsed):
    path = parsed.path
    qs = parse_qs(parsed.query)
    if path == "/api/lanchat/ping":
        with LOCK:
            _load_locked()
            cnt = len(MESSAGES)
        _send_json(handler, 200, {"ok": True, "service": "lanchat", "messages": cnt})
        return True
    if path == "/api/lanchat/pull":
        try:
            since = int((qs.get("since") or ["0"])[0])
        except Exception:
            since = 0
        with LOCK:
            _load_locked()
            batch = [m for m in MESSAGES if m["id"] > since][:50]
            last_id = batch[-1]["id"] if batch else since
            lines = ["NEXT %d" % last_id]
            for m in batch:
                lines.append("\t".join([
                    str(m["id"]),
                    str(m.get("type") or "text"),
                    str(m.get("ts") or ""),
                    str(m.get("origin_device") or ""),
                    _b64(str(m.get("sender_name") or "")),
                    _b64(str(m.get("local_name") or "")),
                    str(int(m.get("size") or 0)),
                    _b64(str(m.get("text") or "")),
                ]))
        _send_bytes(handler, 200, "text/plain; charset=utf-8", ("\n".join(lines) + "\n").encode("utf-8"))
        return True
    if path.startswith("/api/lanchat/file/"):
        try:
            mid = int(path.rsplit("/", 1)[-1])
        except Exception:
            _send_json(handler, 400, {"ok": False, "error": "bad id"})
            return True
        with LOCK:
            _load_locked()
            msg = next((m for m in MESSAGES if m["id"] == mid), None)
            fn = str(msg.get("file") or "") if msg else ""
            apath = os.path.join(FILES_DIR, os.path.basename(fn)) if fn else ""
        if not fn or not os.path.isfile(apath):
            _send_json(handler, 404, {"ok": False, "error": "not found"})
            return True
        try:
            with open(apath, "rb") as f:
                data = f.read()
        except Exception:
            _send_json(handler, 500, {"ok": False, "error": "read failed"})
            return True
        _send_bytes(handler, 200, "audio/amr", data)
        return True
    return False


def handle_post(handler, parsed, raw):
    global NEXT_ID
    path = parsed.path
    if path != "/api/lanchat/send":
        return False
    qs = parse_qs(parsed.query)
    device = (qs.get("device") or [""])[0].strip()
    name = (qs.get("name") or [""])[0].strip() or device or "智伴"
    mtype = (qs.get("type") or ["text"])[0].strip().lower()
    local_name = (qs.get("local") or [""])[0].strip()
    ts = (qs.get("ts") or [""])[0].strip() or time.strftime("%Y%m%d%H%M%S")
    if not device:
        _send_json(handler, 400, {"ok": False, "error": "missing device"})
        return True
    if len(device) > 80:
        device = device[:80]
    if len(name) > 64:
        name = name[:64]
    if len(local_name) > 180:
        local_name = local_name[:180]
    if mtype not in ("text", "voice"):
        _send_json(handler, 400, {"ok": False, "error": "type must be text or voice"})
        return True
    if mtype == "text":
        if not raw or len(raw) > 4096:
            _send_json(handler, 400, {"ok": False, "error": "invalid text body"})
            return True
        text = raw.decode("utf-8", "replace")
        if not text.strip():
            _send_json(handler, 400, {"ok": False, "error": "empty text"})
            return True
    else:
        if not raw or len(raw) < 6 or len(raw) > 512 * 1024:
            _send_json(handler, 400, {"ok": False, "error": "invalid voice body"})
            return True
        text = ""

    with LOCK:
        _load_locked()
        _ensure_dirs()
        if local_name:
            old_id = DEDUPE.get((device, local_name))
            if old_id:
                _send_json(handler, 200, {"ok": True, "id": old_id, "duplicate": True})
                return True
        mid = NEXT_ID
        NEXT_ID += 1
        msg = {
            "id": mid,
            "type": mtype,
            "ts": ts[:32],
            "origin_device": device,
            "sender_name": name,
            "local_name": local_name,
            "size": len(raw),
            "text": text if mtype == "text" else "",
            "created": int(time.time()),
        }
        if mtype == "voice":
            fn = "msg_%d.amr" % mid
            try:
                with open(os.path.join(FILES_DIR, fn), "wb") as f:
                    f.write(raw)
                msg["file"] = fn
            except Exception as e:
                NEXT_ID -= 1
                _send_json(handler, 500, {"ok": False, "error": "save file failed"})
                return True
        MESSAGES.append(msg)
        if local_name:
            DEDUPE[(device, local_name)] = mid
        _prune_locked()
        _save_locked()
    _send_json(handler, 200, {"ok": True, "id": mid})
    return True
