"""
server.py — Panel HTTP 服务器

本模块是小智智伴控制面板的后端 HTTP 服务器，主要功能包括：
1. 提供静态文件服务（HTML/CSS/JS 前端页面）
2. 提供 RESTful API 接口，代理前端请求到设备端 xwebd
3. 支持文件上传（multipart/form-data），并代理到设备端
4. 支持 ADB 端口转发，通过 USB 连接设备
5. 连接真实设备，设备离线时返回连接错误

关键概念：
- xwebd：设备端 HTTP 守护进程，提供系统控制 API（音量、亮度、文件管理等）及助手代理 API，端口 8080
- sair：Assistant 二进制文件名（平台约束不可改名），所有请求通过 xwebd 转发
"""

import json
import logging
import os
import re
import socket
import sys
import time
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote as url_quote, unquote
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import webbrowser
import threading
import subprocess
import shutil
import uuid
import io
import queue
import random
import mimetypes

logger = logging.getLogger("panel.server")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import music_store
import miyin_source
from device_api import XwebdAPI
from config import DEFAULT_DEVICE_HOST, DEFAULT_PANEL_PORT, DEFAULT_XWEBD_PORT
from adb_manager import (is_adb_available, get_adb_status, detect_devices, is_xwebd_installed,
                          check_xwebd_status, deploy_xwebd, update_xwebd,
                          remove_xwebd, start_xwebd, stop_xwebd, restart_xwebd,
                          setup_forward, get_device_ip, get_device_info,
                          check_sair_status, deploy_sair, hot_update_sair, reboot_device,
                          poweroff_device, get_device_logs, _find_adb,
                          init_device, is_device_initialized, factory_reset_device,
                          check_xwebd_env, uninstall_sair)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

PLUGIN_REPO_BASE = os.environ.get(
    "XIAOZHI_PLUGIN_REPO_BASE",
    "https://raw.githubusercontent.com/firkerword/xiaozhi-zhiban/main/plugins/",
).rstrip("/") + "/"
GITHUB_PROXY_PRESETS = [
    {"id": "direct", "name": "GitHub ??", "prefix": ""},
    {"id": "ghproxy", "name": "ghproxy.net", "prefix": "https://ghproxy.net/"},
    {"id": "ghproxy_com", "name": "gh-proxy.com", "prefix": "https://gh-proxy.com/"},
    {"id": "ghfast", "name": "ghfast.top", "prefix": "https://ghfast.top/"},
]
_GITHUB_PROXY_PRESET_MAP = {item["id"]: item for item in GITHUB_PROXY_PRESETS}
_PLUGIN_PROXY_FILE = os.environ.get("XIAOZHI_PLUGIN_PROXY_FILE", "").strip()
if not _PLUGIN_PROXY_FILE:
    _PLUGIN_PROXY_FILE = ("/data/xiaozhi_plugin_proxy.json"
                          if os.path.isdir("/data") else
                          os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin_proxy.json"))
_PLUGIN_REPO_CACHE_FILE = os.path.join(os.path.dirname(_PLUGIN_PROXY_FILE),
                                       "xiaozhi_plugin_repo_cache.json")
_PLUGIN_PROXY_LOCK = threading.Lock()
_PLUGIN_PROXY_CACHE = {"loaded": False, "mode": "direct", "custom": ""}
_PLUGIN_REPO_CACHE = {"ts": 0.0, "data": None}
_PLUGIN_REPO_LOCK = threading.Lock()
_PLUGIN_REPO_REFRESHING = False

XWEBD_PORT = 8080
CLOCK_PORT = 8090

_xwebd_api = None
_xwebd_lock = threading.Lock()
_upload_progress = {}
_upload_progress_lock = threading.Lock()

_plugin_install_progress = {}
_plugin_install_progress_lock = threading.Lock()


def _plugin_install_progress_update(task_id, progress, status, done=False, error=None):
    if not task_id:
        return
    now = time.time()
    info = {
        "progress": max(0, min(100, int(progress))),
        "status": status,
        "done": bool(done),
        "updated": now,
    }
    if error:
        info["error"] = str(error)
    with _plugin_install_progress_lock:
        _plugin_install_progress[task_id] = info
        if len(_plugin_install_progress) > 64:
            cutoff = now - 3600
            for k in list(_plugin_install_progress.keys()):
                if _plugin_install_progress[k].get("updated", 0) < cutoff:
                    _plugin_install_progress.pop(k, None)


def get_panel_logs(lines_count=100):
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.log")
    if not os.path.exists(log_path):
        return []
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        all_lines = f.readlines()
    all_lines = [l.rstrip("\n\r") for l in all_lines]
    return all_lines[-lines_count:] if len(all_lines) > lines_count else all_lines


def _parse_multipart(headers, rfile):
    """解析 multipart/form-data 请求，提取文件名和文件数据

    替代已弃用的 cgi.FieldStorage（Python 3.13 移除）。

    Args:
        headers: HTTP 请求头字典
        rfile: 请求体输入流

    Returns:
        dict: {"filename": str, "data": bytes, "fields": dict} 或 None
    """
    content_type = headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        return None
    boundary = content_type.split("boundary=")[-1].strip()
    if not boundary:
        return None
    content_length = int(headers.get("Content-Length", 0))
    if content_length <= 0:
        return None
    raw = rfile.read(content_length)
    boundary_bytes = b"--" + boundary.encode()
    parts = raw.split(boundary_bytes)
    result = {"filename": None, "data": None, "fields": {}}
    for part in parts:
        if b"Content-Disposition" not in part:
            continue
        header_end = part.find(b"\r\n\r\n")
        if header_end < 0:
            continue
        header = part[:header_end].decode("utf-8", errors="replace")
        body = part[header_end + 4:]
        if body.endswith(b"\r\n"):
            body = body[:-2]
        disp = ""
        for hl in header.split("\r\n"):
            if hl.strip().lower().startswith("content-disposition:"):
                disp = hl.strip()
                break
        if not disp:
            continue
        name = None
        filename = None
        for seg in disp.split(";"):
            seg = seg.strip()
            if "=" not in seg:
                continue
            k, v = seg.split("=", 1)
            k = k.strip().lower()
            v = v.strip().strip('"')
            if k == "name":
                name = v
            elif k == "filename":
                filename = v
        if filename:
            result["filename"] = filename
            result["data"] = body
        elif name:
            result["fields"][name] = body.decode("utf-8", errors="replace")
    return result


def adb_forward_setup(serial=None):
    """设置 ADB 端口转发，将本地端口映射到设备端口

    通过 USB 连接设备时，需要使用 ADB forward 将本地 TCP 端口
    映射到设备上的 xwebd(8080) 端口。

    Args:
        serial: ADB 设备序列号，为 None 时自动选择（仅一台设备时）

    Returns:
        dict: {"ok": True, "serial": "..."} 成功时返回设备序列号
              {"ok": False, "error": "..."} 失败时返回错误信息
    """
    if not is_adb_available():
        return {"ok": False, "error": get_adb_status()["error"] or "ADB not found. Please install Android SDK Platform Tools."}
    try:
        adb_cmd = _find_adb()
        result = subprocess.run([adb_cmd, "devices"], capture_output=True, text=True, timeout=5)
        lines = [l.strip() for l in result.stdout.strip().split("\n") if l.strip() and "List" not in l]
        devices = []
        for l in lines:
            parts = l.split("\t")
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
            elif len(parts) >= 2 and parts[1] == "unauthorized":
                return {"ok": False, "error": "ADB device unauthorized. Please confirm USB debugging on the device."}
        if not devices:
            return {"ok": False, "error": "No ADB device connected. Please connect via USB."}
        target = serial if serial else (devices[0] if len(devices) == 1 else None)
        if not target:
            return {"ok": False, "error": "Multiple ADB devices found", "devices": devices}
        subprocess.run([adb_cmd, "-s", target, "forward", f"tcp:{XWEBD_PORT}", f"tcp:{XWEBD_PORT}"],
                       capture_output=True, text=True, timeout=5, check=True)
        # 待机时钟内置 Web 风格中心端口转发（失败不影响主连接）
        try:
            subprocess.run([adb_cmd, "-s", target, "forward", f"tcp:{CLOCK_PORT}", f"tcp:{CLOCK_PORT}"],
                           capture_output=True, text=True, timeout=5)
        except Exception:
            pass
        logger.info("ADB端口转发设置成功: serial=%s", target)
        return {"ok": True, "serial": target}
    except subprocess.TimeoutExpired:
        logger.warning("ADB端口转发失败: ADB command timed out")
        return {"ok": False, "error": "ADB command timed out"}
    except Exception as e:
        logger.warning("ADB端口转发失败: %s", str(e))
        return {"ok": False, "error": str(e)}


def get_xwebd_api():
    with _xwebd_lock:
        return _xwebd_api


def set_apis(xwebd_api):
    global _xwebd_api
    with _xwebd_lock:
        _xwebd_api = xwebd_api
    logger.info("API实例更新: xwebd=%s", xwebd_api is not None)


def _validate_int_range(value, name, min_val, max_val):
    """验证整数值是否在指定范围内

    Args:
        value: 待验证的值（可以是字符串或数字）
        name: 参数名称（用于错误信息）
        min_val: 允许的最小值
        max_val: 允许的最大值

    Returns:
        tuple: (验证后的整数值, 错误信息) 验证成功时错误信息为 None，
               验证失败时整数值为 None
    """
    try:
        v = int(value)
    except (ValueError, TypeError):
        return None, f"{name} must be a number"
    if v < min_val or v > max_val:
        return None, f"{name} must be between {min_val} and {max_val}"
    return v, None


_API_ROUTES = {}
_STREAM_SENTINEL = object()


def _api_route(method, path):
    def decorator(func):
        _API_ROUTES[(method, path)] = func
        return func
    return decorator


def _requires_xwebd(func):
    def wrapper(handler, xwebd, body, query):
        if not xwebd:
            return {"error": "xwebd not connected"}, 503
        return func(handler, xwebd, body, query)
    return wrapper


@_api_route("POST", "/api/connect")
def _api_connect(handler, xwebd, body, query):
    host = body.get("host", DEFAULT_DEVICE_HOST) if body else DEFAULT_DEVICE_HOST
    is_usb = (host == "localhost" or host == "127.0.0.1")
    logger.info("连接设备: host=%s, usb=%s", host, is_usb)
    if is_usb:
        adb_result = adb_forward_setup()
        if not adb_result.get("ok"):
            return adb_result, 502
    new_xwebd = XwebdAPI(host, XWEBD_PORT)
    xwebd_ok = new_xwebd.check_connection()
    if xwebd_ok:
        sair_status = new_xwebd._request("GET", "/api/assistant/status")
        sair_ok = sair_status and "error" not in sair_status and sair_status.get("running", False)
        set_apis(new_xwebd)
        logger.info("连接结果: xwebd=%s, assistant=%s", xwebd_ok, sair_ok)
        return {"ok": True, "host": host, "xwebd_port": XWEBD_PORT,
                "sair_connected": sair_ok, "xwebd_connected": xwebd_ok}

    set_apis(None)
    if is_usb:
        adb_reachable = False
        adb_serial = None
        try:
            devices = detect_devices()
            if devices:
                adb_reachable = True
                adb_serial = devices[0]["serial"]
                logger.info("xwebd不可达，但ADB设备可用: %s", adb_serial)
        except Exception as e:
            logger.debug("ADB检测异常: %s", e)

        if adb_reachable:
            return {"ok": True, "host": host, "xwebd_connected": False,
                    "sair_connected": False, "adb_reachable": True,
                    "adb_serial": adb_serial}, 200
    logger.warning("连接失败: host=%s", host)
    return {"ok": False, "error": "无法连接设备，请检查设备是否开机及IP地址是否正确",
            "host": host, "sair_connected": False, "xwebd_connected": False,
            "adb_reachable": False}, 502


@_api_route("GET", "/api/info")
def _api_info(handler, xwebd, body, query):
    return {
        "mode": "LIVE",
        "xwebd_host": xwebd.host if xwebd else None,
        "xwebd_port": xwebd.port if xwebd else XWEBD_PORT,
        "xwebd_connected": xwebd.connected if xwebd else False,
    }


@_api_route("GET", "/api/music/list")
def _api_music_list(handler, xwebd, body, query):
    try:
        return {"ok": True, "songs": music_store.list_songs()}
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500


@_api_route("POST", "/api/music/upload")
def _api_music_upload(handler, xwebd, body, query):
    content_type = handler.headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        return {"ok": False, "error": "需要 multipart/form-data 上传音频文件"}, 400
    try:
        content_length = int(handler.headers.get("Content-Length", 0) or 0)
    except (TypeError, ValueError):
        content_length = 0
    if content_length <= 0:
        return {"ok": False, "error": "上传内容为空"}, 400
    if content_length > music_store.MAX_UPLOAD_BYTES + 1024 * 1024:
        return {"ok": False, "error": "文件过大（最大 30MB）"}, 413
    parsed = _parse_multipart(handler.headers, handler.rfile)
    if not parsed or not parsed.get("filename") or parsed.get("data") is None:
        return {"ok": False, "error": "未找到上传的音频文件"}, 400
    fields = parsed.get("fields") or {}
    try:
        song = music_store.add_song(
            parsed["filename"], parsed["data"],
            title=fields.get("title", ""), aliases=fields.get("aliases", ""),
        )
        return {"ok": True, "song": song}
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        logger.error("music upload failed: %s", e)
        return {"ok": False, "error": "保存失败：%s" % str(e)[:120]}, 500


@_api_route("POST", "/api/music/delete")
def _api_music_delete(handler, xwebd, body, query):
    sid = (body or {}).get("id", "") if isinstance(body, dict) else ""
    try:
        ok = music_store.delete_song(sid)
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500
    if not ok:
        return {"ok": False, "error": "歌曲不存在"}, 404
    return {"ok": True}


@_api_route("GET", "/api/music/search")
def _api_music_search(handler, xwebd, body, query):
    q = ""
    if isinstance(query, dict):
        q = (query.get("q") or [""])[0]
    q = str(q or "").strip()
    if not q:
        return {"ok": False, "error": "请输入歌名或歌手"}, 400
    try:
        info = miyin_source.search_candidates(q)
        return {"ok": True, **info}
    except Exception as e:
        logger.warning("music search failed: %s", e)
        return {"ok": False, "error": "搜索失败：%s" % str(e)[:160]}, 502


@_api_route("POST", "/api/music/favorite/add")
def _api_music_favorite_add(handler, xwebd, body, query):
    candidate = (body or {}).get("candidate") if isinstance(body, dict) else None
    if not isinstance(candidate, dict):
        return {"ok": False, "error": "缺少歌曲信息"}, 400
    try:
        song = miyin_source.favorite_candidate(candidate)
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        logger.warning("music favorite add failed: %s", e)
        return {"ok": False, "error": "收藏失败：%s" % str(e)[:160]}, 502
    if not song:
        return {"ok": False, "error": "收藏失败，请换一个搜索结果重试"}, 502
    return {"ok": True, "song": song}


@_api_route("POST", "/api/music/playlist/fetch")
def _api_music_playlist_fetch(handler, xwebd, body, query):
    url = (body or {}).get("url", "") if isinstance(body, dict) else ""
    url = str(url or "").strip()
    if not url:
        return {"ok": False, "error": "缺少歌单链接"}, 400
    try:
        info = miyin_source.fetch_playlist(url)
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        logger.warning("music playlist fetch failed: %s", e)
        return {"ok": False, "error": "歌单解析失败：%s" % str(e)[:160]}, 502
    return {"ok": True, **info}


@_api_route("POST", "/api/music/favorite/import")
def _api_music_favorite_import(handler, xwebd, body, query):
    q = (body or {}).get("query", "") if isinstance(body, dict) else ""
    q = str(q or "").strip()
    if not q:
        return {"ok": False, "error": "歌单行内容为空"}, 400
    try:
        info = miyin_source.import_favorite(q)
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        logger.warning("music favorite import failed q=%r: %s", q[:80], e)
        return {"ok": False, "error": str(e)[:160]}, 502
    return {"ok": True, **(info if isinstance(info, dict) else {"song": info})}


@_api_route("POST", "/api/music/favorite/remove")
def _api_music_favorite_remove(handler, xwebd, body, query):
    sid = (body or {}).get("id", "") if isinstance(body, dict) else ""
    try:
        song = music_store.set_favorite(sid, False)
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500
    if not song:
        return {"ok": False, "error": "歌曲不存在"}, 404
    return {"ok": True, "song": song}


_MUSIC_MODE_LABELS = {
    "order": "顺序播放",
    "random": "随机播放",
    "repeat": "列表循环",
    "one": "单曲循环",
}


@_api_route("GET", "/api/music/device/status")
def _api_music_device_status(handler, xwebd, body, query):
    if not xwebd:
        return {"ok": True, "online": False, "playing": False, "paused": False,
                "song": False, "title": "", "id": "", "pos": 0, "duration": 0,
                "mode": "order", "mode_label": _MUSIC_MODE_LABELS["order"],
                "error": "设备未连接"}
    st = xwebd._request("GET", "/api/media/status", timeout=4)
    if not isinstance(st, dict) or st.get("error"):
        return {"ok": True, "online": False, "playing": False, "paused": False,
                "song": False, "title": "", "id": "", "pos": 0, "duration": 0,
                "mode": "order", "mode_label": _MUSIC_MODE_LABELS["order"],
                "error": "设备无响应：%s" % str((st or {}).get("error") or "unknown")}
    song_id = str(st.get("id") or "")
    mode = str(st.get("mode") or "order").strip().lower()
    if mode not in _MUSIC_MODE_LABELS:
        mode = "order"
    lib_song = music_store.get_song(song_id) if song_id else None
    out = {
        "ok": True,
        "online": True,
        "playing": bool(st.get("playing")),
        "paused": bool(st.get("paused")),
        "song": bool(st.get("song")),
        "title": str(st.get("title") or ""),
        "id": song_id,
        "pos": max(0, int(st.get("pos") or 0)),
        "duration": max(0, int(st.get("duration") or 0)),
        "mode": mode,
        "mode_label": _MUSIC_MODE_LABELS[mode],
    }
    if lib_song:
        out["library_id"] = lib_song.get("id")
        out["title"] = lib_song.get("title") or out["title"]
        out["singer"] = lib_song.get("singer") or ""
        try:
            ld = int(round(float(lib_song.get("duration") or 0)))
            if ld > 0:
                out["duration"] = ld
        except Exception:
            pass
    try:
        cfg = xwebd.get_assistant_config()
        if isinstance(cfg, dict) and "volume" in cfg:
            try:
                out["volume"] = max(0, min(100, int(round(float(cfg.get("volume") or 0) * 100.0 / 40.0))))
            except Exception:
                pass
    except Exception:
        pass
    return out


@_api_route("POST", "/api/music/device/command")
def _api_music_device_command(handler, xwebd, body, query):
    if not isinstance(body, dict):
        return {"ok": False, "error": "无效请求"}, 400
    if not xwebd:
        return {"ok": False, "error": "设备未连接"}, 503
    action = str(body.get("action") or "").strip().lower()

    def send_media_cmd(payload):
        res = xwebd._request("POST", "/api/media/command", payload, timeout=6)
        if not isinstance(res, dict) or res.get("error"):
            raise RuntimeError(str((res or {}).get("error") or "设备命令发送失败"))

    try:
        if action == "play":
            sid = str(body.get("id") or "").strip()
            song = music_store.get_song(sid)
            if not song:
                return {"ok": False, "error": "歌曲不存在"}, 404
            send_media_cmd({"cmd": "music_play", "query": sid})
            return {"ok": True, "song": song}
        if action == "toggle":
            send_media_cmd({"cmd": "media_toggle"})
            return {"ok": True}
        if action == "stop":
            send_media_cmd({"cmd": "media_stop"})
            return {"ok": True}
        if action == "seek":
            try:
                pos = int(body.get("pos") or 0)
            except Exception:
                return {"ok": False, "error": "无效进度"}, 400
            pos = max(0, min(3600, pos))
            send_media_cmd({"cmd": "media_seek", "pos": pos})
            return {"ok": True, "pos": pos}
        if action == "mode":
            mode = str(body.get("mode") or "").strip().lower()
            if mode not in _MUSIC_MODE_LABELS:
                return {"ok": False, "error": "无效播放模式"}, 400
            send_media_cmd({"cmd": "media_mode", "mode": mode})
            return {"ok": True, "mode": mode, "mode_label": _MUSIC_MODE_LABELS[mode]}
        if action in ("next", "prev"):
            st = xwebd._request("GET", "/api/media/status", timeout=4)
            cur_id = str((st or {}).get("id") or "") if isinstance(st, dict) else ""
            mode = str((st or {}).get("mode") or "order").strip().lower() if isinstance(st, dict) else "order"
            if mode not in _MUSIC_MODE_LABELS:
                mode = "order"
            songs = music_store.list_songs()
            if not songs:
                return {"ok": False, "error": "歌曲库为空"}, 400
            idx = -1
            for i, s in enumerate(songs):
                if s.get("id") == cur_id:
                    idx = i
                    break
            if mode == "random" and len(songs) > 1:
                if idx < 0:
                    nxt = random.randrange(len(songs))
                else:
                    nxt = random.randrange(len(songs) - 1)
                    if nxt >= idx:
                        nxt += 1
            elif idx < 0:
                nxt = 0 if action == "next" else len(songs) - 1
            else:
                nxt = (idx + (1 if action == "next" else -1)) % len(songs)
            song = songs[nxt]
            send_media_cmd({"cmd": "music_play", "query": str(song.get("id") or "")})
            return {"ok": True, "song": song}
        if action == "volume":
            try:
                pct = int(round(float(body.get("volume") if body.get("volume") is not None else 50)))
            except Exception:
                pct = 50
            pct = max(0, min(100, pct))
            dev_vol = int(round(pct * 40.0 / 100.0))
            res = xwebd.set_assistant_config({"volume": dev_vol})
            if not isinstance(res, dict) or res.get("error"):
                return {"ok": False, "error": "音量设置失败：%s" % str((res or {}).get("error") or "")}, 502
            return {"ok": True, "volume": pct, "device_volume": dev_vol}
        return {"ok": False, "error": "未知播放操作"}, 400
    except Exception as e:
        logger.warning("device music command failed action=%s: %s", action, e)
        return {"ok": False, "error": "设备命令失败：%s" % str(e)[:140]}, 502


@_api_route("GET", "/api/music/tf_folder")
def _api_music_tf_folder_get(handler, xwebd, body, query):
    if not xwebd:
        return {"ok": True, "online": False, "text": ""}
    res = xwebd._request("GET", "/api/media/tf_folder", timeout=5)
    if not isinstance(res, dict) or res.get("error"):
        return {"ok": False, "error": "读取 TF 音乐文件夹失败：%s" % str((res or {}).get("error") or "unknown")}, 502
    return {"ok": True, "text": str(res.get("text") or "")}


@_api_route("POST", "/api/music/tf_folder")
def _api_music_tf_folder_save(handler, xwebd, body, query):
    if not xwebd:
        return {"ok": False, "error": "设备未连接"}, 503
    text = str((body or {}).get("text") or "") if isinstance(body, dict) else ""
    res = xwebd._request("POST", "/api/media/tf_folder", {"text": text}, timeout=5)
    if not isinstance(res, dict) or res.get("error"):
        return {"ok": False, "error": str((res or {}).get("error") or "保存失败")}, 400
    return {"ok": True, "text": str(res.get("text") or "")}


@_api_route("GET", "/api/music/miyin")
def _api_music_miyin_get(handler, xwebd, body, query):
    try:
        return {"ok": True, "config": miyin_source.public_config()}
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500


@_api_route("POST", "/api/music/miyin")
def _api_music_miyin_save(handler, xwebd, body, query):
    try:
        cfg = miyin_source.save_config(body if isinstance(body, dict) else {})
        return {"ok": True, "config": cfg}
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500


@_api_route("POST", "/api/music/miyin/test")
def _api_music_miyin_test(handler, xwebd, body, query):
    try:
        info = miyin_source.test_connection(body if isinstance(body, dict) else {})
        return {"ok": True, "info": info}
    except miyin_source.MiYinError as e:
        return {"ok": False, "error": str(e), "code": e.code}, (400 if e.status in (400, 401, 403, 404) else 502)
    except ValueError as e:
        return {"ok": False, "error": str(e)}, 400
    except Exception as e:
        return {"ok": False, "error": str(e)}, 502


@_api_route("POST", "/api/music/miyin/probe")
def _api_music_miyin_probe(handler, xwebd, body, query):
    q = str((body or {}).get("query") or "").strip() if isinstance(body, dict) else ""
    if not q:
        return {"ok": False, "error": "请输入要测试的歌名"}, 400
    try:
        res = miyin_source.probe(q[:120])
        return res
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500


@_api_route("POST", "/api/adb-forward")
def _api_adb_forward(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    return adb_forward_setup(serial)


@_api_route("GET", "/api/status")
def _api_status(handler, xwebd, body, query):
    result = {}
    if xwebd:
        xwebd_status = xwebd._request("GET", "/api/system", timeout=10)
        if xwebd_status and "error" not in xwebd_status:
            result.update(xwebd_status)
        sair_status = xwebd._request("GET", "/api/assistant/status", timeout=5)
        if sair_status and "error" not in sair_status:
            if "state" in sair_status:
                result["state"] = sair_status["state"]
            if "version" in sair_status:
                result["assistant_version"] = sair_status["version"]
            result["assistant_installed"] = sair_status.get("installed", False)
            result["assistant_running"] = sair_status.get("running", False)
            if "activation_code" in sair_status:
                result["activation_code"] = sair_status["activation_code"]
            if "ws_url" in sair_status:
                result["ws_url"] = sair_status["ws_url"]
    if not result:
        return {"error": "Not connected"}, 503
    return result


WXBRIDGE_FLAG_PATH = "/var/upgrade/wxbridge.enabled"


@_api_route("GET", "/api/wxbridge")
@_requires_xwebd
def _api_wxbridge_get(handler, xwebd, body, query):
    r = xwebd._request("GET", "/api/files/download?path=" + url_quote(WXBRIDGE_FLAG_PATH, safe=""), timeout=5)
    enabled = not (isinstance(r, dict) and r.get("error"))
    return {"ok": True, "enabled": enabled}


@_api_route("POST", "/api/wxbridge")
@_requires_xwebd
def _api_wxbridge_set(handler, xwebd, body, query):
    body = body if isinstance(body, dict) else {}
    enabled = bool(body.get("enabled"))
    if enabled:
        res = xwebd._request(
            "POST", "/api/upload",
            body=b"1\n",
            headers={"Content-Type": "application/octet-stream", "X-Filename": "wxbridge.enabled"},
            timeout=15,
        )
        if not res or res.get("error"):
            return {"ok": False, "error": "????: %s" % (res or {}).get("error", "unknown")}, 502
    else:
        res = xwebd._request("DELETE", "/api/files/download?path=" + url_quote(WXBRIDGE_FLAG_PATH, safe=""), timeout=10)
        if isinstance(res, dict) and res.get("error") and "not found" not in str(res.get("error")).lower() and "no such" not in str(res.get("error")).lower():
            return {"ok": False, "error": "????: %s" % res.get("error")}, 502
    return {"ok": True, "enabled": enabled}


@_api_route("GET", "/api/services")
@_requires_xwebd
def _api_services(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/services")

@_api_route("POST", "/api/services/toggle")
@_requires_xwebd
def _api_services_toggle(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/services/toggle", data=body)


@_api_route("GET", "/api/backlight")
@_requires_xwebd
def _api_backlight_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/backlight")


@_api_route("PUT", "/api/backlight")
@_requires_xwebd
def _api_backlight_put(handler, xwebd, body, query):
    return xwebd._request("PUT", "/api/backlight", data=body)


def _clock_device_request(method, path, data=None, timeout=5):
    """代理到设备端 xclock 内置 Web 风格中心（设备 8090 端口）"""
    with _xwebd_lock:
        api = _xwebd_api
    host = getattr(api, "host", None) if api else None
    if not host:
        return {"ok": False, "error": "Not connected"}, 503
    url = f"http://{host}:{CLOCK_PORT}{path}"
    headers = {"Content-Type": "application/json"} if data else {}
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8", errors="replace"))
            if not isinstance(err, dict):
                err = {}
        except Exception:
            err = {}
        err.setdefault("ok", False)
        err.setdefault("error", f"HTTP {e.code}")
        return err, e.code
    except Exception as e:
        return {"ok": False, "error": f"待机时钟 Web 服务不可达（请确认 xclock 已运行）: {e}"}, 502


@_api_route("GET", "/api/clock/styles")
def _api_clock_styles(handler, xwebd, body, query):
    return _clock_device_request("GET", "/api/styles")


@_api_route("POST", "/api/clock/style")
def _api_clock_style(handler, xwebd, body, query):
    style = ""
    if isinstance(body, dict):
        style = str(body.get("style", ""))
    payload = json.dumps({"style": style}).encode("utf-8")
    return _clock_device_request("POST", "/api/style", payload)


@_api_route("POST", "/api/clock/show")
def _api_clock_show(handler, xwebd, body, query):
    return _clock_device_request("POST", "/api/show", b"{}")


@_api_route("GET", "/api/usb/mode")
@_requires_xwebd
def _api_usb_mode_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/usb/mode")


@_api_route("GET", "/api/plugin/battery/status")
@_requires_xwebd
def _api_battery_status(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/battery/status")


@_api_route("GET", "/api/plugin/battery/config")
@_requires_xwebd
def _api_battery_config_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/battery/config")


@_api_route("POST", "/api/plugin/battery/config")
@_requires_xwebd
def _api_battery_config_post(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/battery/config", data=body or {})


@_api_route("GET", "/api/plugin/alarm/config")
@_requires_xwebd
def _api_plugin_alarm_config_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/alarm/config", timeout=5)


@_api_route("POST", "/api/plugin/alarm/config")
@_requires_xwebd
def _api_plugin_alarm_config_set(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/config", data=body or {}, timeout=5)


@_api_route("GET", "/api/plugin/alarm/list")
@_requires_xwebd
def _api_plugin_alarm_list(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/alarm/list", timeout=6)


@_api_route("POST", "/api/plugin/alarm/add")
@_requires_xwebd
def _api_plugin_alarm_add(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/add", data=body or {}, timeout=6)


@_api_route("POST", "/api/plugin/alarm/update")
@_requires_xwebd
def _api_plugin_alarm_update(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/update", data=body or {}, timeout=6)


@_api_route("POST", "/api/plugin/alarm/delete")
@_requires_xwebd
def _api_plugin_alarm_delete(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/delete", data=body or {}, timeout=6)


@_api_route("POST", "/api/plugin/alarm/toggle")
@_requires_xwebd
def _api_plugin_alarm_toggle(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/toggle", data=body or {}, timeout=6)


@_api_route("POST", "/api/plugin/alarm/dismiss")
@_requires_xwebd
def _api_plugin_alarm_dismiss(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/alarm/dismiss", data=body or {}, timeout=6)


@_api_route("GET", "/api/plugin/demo/ping")
@_requires_xwebd
def _api_demo_ping(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/demo/ping")


@_api_route("POST", "/api/plugin/demo/echo")
@_requires_xwebd
def _api_demo_echo(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/demo/echo", data=body or {})


@_api_route("GET", "/api/plugin/demo/crash")
@_requires_xwebd
def _api_demo_crash(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/demo/crash")


@_api_route("GET", "/api/plugin/wakecfg/config")
@_requires_xwebd
def _api_wakecfg_config_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/wakecfg/config")


@_api_route("POST", "/api/plugin/wakecfg/config")
@_requires_xwebd
def _api_wakecfg_config_post(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/wakecfg/config", data=body or {})


@_api_route("GET", "/api/plugin/wake_reply/config")
@_requires_xwebd
def _api_wake_reply_config_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/wake_reply/config")


@_api_route("POST", "/api/plugin/wake_reply/config")
@_requires_xwebd
def _api_wake_reply_config_post(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/wake_reply/config", data=body or {})


@_api_route("POST", "/api/plugin/wake_reply/preview")
@_requires_xwebd
def _api_wake_reply_preview(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/wake_reply/preview", data=body or {})


@_api_route("GET", "/api/diag")
@_requires_xwebd
def _api_xwebd_diag(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/diag")


@_api_route("GET", "/api/plugins")
@_requires_xwebd
def _api_plugins(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugins")


@_api_route("POST", "/api/plugins/restart")
@_requires_xwebd
def _api_plugins_restart(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugins/restart", data=body)


@_api_route("POST", "/api/plugins/remove")
@_requires_xwebd
def _api_plugins_remove(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugins/remove", data=body)


@_api_route("POST", "/api/plugins/install")
@_requires_xwebd
def _api_plugins_install(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugins/install", data=body)


@_api_route("POST", "/api/plugins/toggle")
@_requires_xwebd
def _api_plugins_toggle(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugins/toggle", data=body)


def _load_plugin_proxy_settings():
    """?????? GitHub ?????HAOS ???? /data??"""
    with _PLUGIN_PROXY_LOCK:
        if _PLUGIN_PROXY_CACHE.get("loaded"):
            return {"mode": _PLUGIN_PROXY_CACHE["mode"],
                    "custom": _PLUGIN_PROXY_CACHE["custom"]}
        mode = "direct"
        custom = ""
        if os.path.exists(_PLUGIN_PROXY_FILE):
            try:
                with open(_PLUGIN_PROXY_FILE, "r", encoding="utf-8") as f:
                    obj = json.load(f)
                if isinstance(obj, dict):
                    mode = str(obj.get("mode") or "direct").strip()
                    custom = str(obj.get("custom") or "").strip()
            except Exception as e:
                logger.warning("??????????: %s", e)
        if mode not in _GITHUB_PROXY_PRESET_MAP and mode != "custom":
            mode = "direct"
        _PLUGIN_PROXY_CACHE.update(loaded=True, mode=mode, custom=custom)
        return {"mode": mode, "custom": custom}


def _save_plugin_proxy_settings(mode, custom):
    with _PLUGIN_PROXY_LOCK:
        _PLUGIN_PROXY_CACHE.update(loaded=True, mode=mode, custom=custom)
    try:
        parent = os.path.dirname(_PLUGIN_PROXY_FILE)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        tmp = _PLUGIN_PROXY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"mode": mode, "custom": custom}, f, ensure_ascii=False)
        os.replace(tmp, _PLUGIN_PROXY_FILE)
    except Exception as e:
        logger.warning("??????????: %s", e)
        return False
    return True


def _effective_plugin_proxy_prefix(mode, custom):
    if mode == "custom":
        return (custom or "").strip()
    preset = _GITHUB_PROXY_PRESET_MAP.get(mode)
    return preset["prefix"] if preset else ""


def _plugin_repo_settings_public():
    cfg = _load_plugin_proxy_settings()
    prefix = _effective_plugin_proxy_prefix(cfg["mode"], cfg["custom"])
    return {
        "ok": True,
        "mode": cfg["mode"],
        "custom": cfg["custom"],
        "proxy_prefix": prefix,
        "presets": GITHUB_PROXY_PRESETS,
        "repo_base": PLUGIN_REPO_BASE,
    }


def _plugin_proxy_url(url):
    """?????? GitHub URL ????? URL?? GitHub ???????"""
    if not (url.startswith("https://raw.githubusercontent.com/")
            or url.startswith("https://github.com/")
            or url.startswith("https://codeload.github.com/")):
        return url
    cfg = _load_plugin_proxy_settings()
    prefix = _effective_plugin_proxy_prefix(cfg["mode"], cfg["custom"])
    if not prefix:
        return url
    if "{url}" in prefix:
        return prefix.replace("{url}", url)
    if not prefix.endswith("/"):
        prefix += "/"
    return prefix + url


def _repo_http_get(rel_path, timeout=12):
    """??????????????????????? GitHub ????"""
    rel = str(rel_path or "").strip()
    if (not rel or rel.startswith("/") or ".." in rel or "\\" in rel
            or any(ord(ch) < 32 for ch in rel)):
        raise ValueError("invalid repo path")
    url = PLUGIN_REPO_BASE + url_quote(rel, safe="/")
    # ?? GitHub raw CDN 5 ???????????/??????
    url += ("&" if "?" in url else "?") + "ts=%d" % int(time.time())
    url = _plugin_proxy_url(url)
    req = Request(url, headers={"User-Agent": "xiaozhi-console/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


REPO_ROOT_BASE = (PLUGIN_REPO_BASE[:-len("plugins/")]
                  if PLUGIN_REPO_BASE.endswith("plugins/") else PLUGIN_REPO_BASE)


def _repo_root_http_get(rel_path, timeout=15):
    """读取主仓库根目录文件（device/...），复用 GitHub 代理设置。"""
    rel = str(rel_path or "").strip()
    if (not rel or rel.startswith("/") or ".." in rel or "\\" in rel
            or any(ord(ch) < 32 for ch in rel)):
        raise ValueError("invalid repo path")
    url = REPO_ROOT_BASE + url_quote(rel, safe="/")
    url += ("&" if "?" in url else "?") + "ts=%d" % int(time.time())
    url = _plugin_proxy_url(url)
    req = Request(url, headers={"User-Agent": "xiaozhi-console/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _ver_nums(v):
    return [int(x) for x in re.findall(r"\d+", str(v or ""))]


def _ver_cmp(a, b):
    pa, pb = _ver_nums(a), _ver_nums(b)
    n = max(len(pa), len(pb))
    pa += [0] * (n - len(pa))
    pb += [0] * (n - len(pb))
    return (pa > pb) - (pa < pb)


def _load_repo_disk_cache():
    try:
        if not os.path.exists(_PLUGIN_REPO_CACHE_FILE):
            return None
        with open(_PLUGIN_REPO_CACHE_FILE, "r", encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict) and isinstance(obj.get("plugins"), list):
            return obj
    except Exception as e:
        logger.warning("????????????: %s", e)
    return None


def _save_repo_disk_cache(data):
    try:
        parent = os.path.dirname(_PLUGIN_REPO_CACHE_FILE)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        tmp = _PLUGIN_REPO_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, _PLUGIN_REPO_CACHE_FILE)
    except Exception as e:
        logger.warning("????????????: %s", e)


def _clear_plugin_repo_cache():
    global _PLUGIN_REPO_CACHE
    with _PLUGIN_REPO_LOCK:
        _PLUGIN_REPO_CACHE = {"ts": 0.0, "data": None}
    try:
        if os.path.exists(_PLUGIN_REPO_CACHE_FILE):
            os.remove(_PLUGIN_REPO_CACHE_FILE)
    except Exception:
        pass


def _download_plugin_repo():
    idx = json.loads(_repo_http_get("index.json", timeout=10).decode("utf-8"))
    items = idx.get("plugins", []) if isinstance(idx, dict) else []
    rels = []
    for item in items:
        rel = item.get("manifest") if isinstance(item, dict) else None
        if rel and rel not in rels:
            rels.append(rel)
    manifests = {}
    if rels:
        try:
            from concurrent.futures import ThreadPoolExecutor
            def _get_manifest(rel):
                return json.loads(_repo_http_get(rel, timeout=8).decode("utf-8"))
            with ThreadPoolExecutor(max_workers=min(6, len(rels))) as ex:
                futs = {rel: ex.submit(_get_manifest, rel) for rel in rels}
                for rel, fut in futs.items():
                    try:
                        manifests[rel] = fut.result()
                    except Exception as e:
                        manifests[rel] = e
        except Exception:
            for rel in rels:
                try:
                    manifests[rel] = json.loads(_repo_http_get(rel, timeout=8).decode("utf-8"))
                except Exception as e:
                    manifests[rel] = e
    plugins = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        rel_manifest = item.get("manifest")
        if rel_manifest:
            mf = manifests.get(rel_manifest)
            if isinstance(mf, Exception):
                entry["manifest_error"] = str(mf)
            elif isinstance(mf, dict):
                entry["manifest"] = mf
        plugins.append(entry)
    cfg = _load_plugin_proxy_settings()
    return {
        "ok": True,
        "repo": idx.get("repo", ""),
        "updated": idx.get("updated", ""),
        "base_url": idx.get("base_url", PLUGIN_REPO_BASE),
        "proxy_mode": cfg["mode"],
        "plugins": plugins,
    }


def _refresh_plugin_repo_bg():
    global _PLUGIN_REPO_REFRESHING
    try:
        data = _download_plugin_repo()
        with _PLUGIN_REPO_LOCK:
            _PLUGIN_REPO_CACHE["ts"] = time.time()
            _PLUGIN_REPO_CACHE["data"] = data
        _save_repo_disk_cache(data)
    except Exception as e:
        logger.warning("??????????: %s", e)
    finally:
        with _PLUGIN_REPO_LOCK:
            _PLUGIN_REPO_REFRESHING = False


def _fetch_plugin_repo(force=False):
    """????????????????????????????????"""
    global _PLUGIN_REPO_REFRESHING
    now = time.time()
    with _PLUGIN_REPO_LOCK:
        cached = _PLUGIN_REPO_CACHE.get("data")
        if cached is None:
            disk = _load_repo_disk_cache()
            if disk is not None:
                cached = disk
                _PLUGIN_REPO_CACHE["data"] = disk
                _PLUGIN_REPO_CACHE["ts"] = 0.0
        age = now - _PLUGIN_REPO_CACHE.get("ts", 0.0)
        if not force and cached is not None:
            if age >= 300 and not _PLUGIN_REPO_REFRESHING:
                _PLUGIN_REPO_REFRESHING = True
                threading.Thread(target=_refresh_plugin_repo_bg, daemon=True).start()
            return cached
    data = _download_plugin_repo()
    with _PLUGIN_REPO_LOCK:
        _PLUGIN_REPO_CACHE["ts"] = time.time()
        _PLUGIN_REPO_CACHE["data"] = data
    _save_repo_disk_cache(data)
    return data


def _xwebd_upload_plugin_file(xwebd, filename, data, timeout=60):
    # http.client 头部按 latin-1 发送；中文文件名先转 UTF-8 字节，设备端按原始字节保存
    header_name = str(filename)
    try:
        header_name.encode("latin-1")
    except UnicodeEncodeError:
        header_name = header_name.encode("utf-8").decode("latin-1")
    res = None
    for attempt in range(3):
        res = xwebd._request(
            "POST", "/api/upload",
            body=data,
            headers={"Content-Type": "application/octet-stream", "X-Filename": header_name},
            timeout=timeout,
        )
        if not res or not res.get("error") or "upload in progress" not in str(res.get("error", "")).lower():
            return res
        if attempt < 2:
            time.sleep(0.35)
    return res


@_api_route("GET", "/api/updates/local")
@_requires_xwebd
def _api_updates_local(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/updates/local", timeout=10)


@_api_route("GET", "/api/updates/config")
@_requires_xwebd
def _api_updates_config_get(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/updates/config", timeout=8)


@_api_route("PUT", "/api/updates/config")
@_requires_xwebd
def _api_updates_config_put(handler, xwebd, body, query):
    return xwebd._request("PUT", "/api/updates/config", data=body if isinstance(body, dict) else {}, timeout=8)


@_api_route("GET", "/api/updates/check")
@_requires_xwebd
def _api_updates_check(handler, xwebd, body, query):
    local = xwebd._request("GET", "/api/updates/local", timeout=10)
    if not isinstance(local, dict) or local.get("error"):
        err = (local or {}).get("error", "unknown") if isinstance(local, dict) else "invalid response"
        return {"ok": False, "error": "读取设备版本失败: %s" % err}, 502
    asst = xwebd._request("GET", "/api/assistant/status", timeout=6)
    if not isinstance(asst, dict) or asst.get("error"):
        asst = {}
    fetch_errs = []

    def _fetch_text(rel):
        try:
            return _repo_root_http_get(rel, timeout=12).decode("utf-8", "replace").strip()
        except Exception as e:
            fetch_errs.append("%s: %s" % (rel, e))
            return ""

    def _fetch_json(rel):
        try:
            return json.loads(_repo_root_http_get(rel, timeout=12).decode("utf-8", "replace"))
        except Exception as e:
            fetch_errs.append("%s: %s" % (rel, e))
            return None

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3) as ex:
        fx = ex.submit(_fetch_text, "device/xwebd/.version")
        fs = ex.submit(_fetch_text, "device/assistant/.version")
        fc = ex.submit(_fetch_json, "plugins/xclock/manifest.json")
        latest_x = fx.result()
        latest_s = fs.result()
        xclock_mf = fc.result()

    cur_x = (local.get("xwebd") or {}).get("version", "") if isinstance(local.get("xwebd"), dict) else str(local.get("xwebd") or "")
    cur_s = asst.get("version") or ((local.get("sair") or {}).get("version") if isinstance(local.get("sair"), dict) else "")
    xloc = local.get("xclock") if isinstance(local.get("xclock"), dict) else {}
    components = [
        {
            "id": "xwebd", "name": "xwebd 设备控制台", "type": "xwebd", "installed": True,
            "current": cur_x, "latest": latest_x,
            "needsUpdate": bool(latest_x and _ver_cmp(latest_x, cur_x) > 0),
        },
        {
            "id": "sair", "name": "sair 语音助手", "type": "sair", "installed": True,
            "current": cur_s, "latest": latest_s,
            "needsUpdate": bool(latest_s and _ver_cmp(latest_s, cur_s) > 0),
        },
        {
            "id": "xclock", "name": "xclock 待机时钟（含 launcher）", "type": "xclock", "installed": bool(xloc.get("installed")),
            "current": xloc.get("version", ""), "latest": (xclock_mf or {}).get("version", ""),
            "needsUpdate": bool(xloc.get("installed") and xclock_mf and xclock_mf.get("version")
                                and _ver_cmp(xclock_mf.get("version"), xloc.get("version", "")) > 0),
        },
    ]
    cfg = _plugin_repo_settings_public()
    out = {
        "ok": True,
        "components": components,
        "updates": len([c for c in components if c.get("needsUpdate")]),
        "proxy_mode": cfg.get("mode", "direct"),
        "proxy_prefix": cfg.get("proxy_prefix", ""),
        "checked_at": int(time.time()),
        "fetch_errors": fetch_errs,
    }
    if len(fetch_errs) >= 3:
        return {"ok": False, "error": "无法读取 GitHub 版本信息（请更换 GitHub 线路后重试）", "detail": fetch_errs}, 502
    return out


@_api_route("POST", "/api/updates/run")
@_requires_xwebd
def _api_updates_run(handler, xwebd, body, query):
    body = body if isinstance(body, dict) else {}
    comp = str(body.get("component") or "").strip().lower()
    if comp not in ("xwebd", "sair", "xclock"):
        return {"ok": False, "error": "不支持的系统组件"}, 400
    logger.info("服务端执行系统更新: %s", comp)
    if comp == "xwebd":
        data = _repo_root_http_get("device/xwebd/prebuilt/xwebd", timeout=30)
        if len(data) < 100000:
            return {"ok": False, "error": "xwebd 文件大小异常"}, 502
        up = _xwebd_upload_plugin_file(xwebd, "xwebd_new", data, timeout=90)
        if not up or up.get("error"):
            return {"ok": False, "error": "上传 xwebd_new 失败: %s" % ((up or {}).get("error", "unknown"))}, 502
        time.sleep(0.5)
        r2 = xwebd._request("POST", "/api/self-update", data={}, timeout=8)
        if isinstance(r2, dict) and r2.get("error"):
            msg = str(r2.get("error", ""))
            if not any(k in msg.lower() for k in ("timed out", "reset", "closed", "remote end", "connection")):
                return {"ok": False, "error": "触发自更新失败: %s" % msg}, 502
        return {"ok": True, "component": "xwebd", "rebooting": True,
                "message": "xwebd 已替换，设备即将重启"}

    if comp == "sair":
        data = _repo_root_http_get("device/assistant/prebuilt/sair", timeout=30)
        if len(data) < 500000:
            return {"ok": False, "error": "sair 文件大小异常"}, 502
        up = _xwebd_upload_plugin_file(xwebd, "sair_new", data, timeout=90)
        if not up or up.get("error"):
            return {"ok": False, "error": "上传 sair_new 失败: %s" % ((up or {}).get("error", "unknown"))}, 502
        latest = _repo_root_http_get("device/assistant/.version", timeout=10).decode("utf-8", "replace").strip()
        res = xwebd._request("POST", "/api/assistant/upgrade", data={}, timeout=15)
        if isinstance(res, dict) and res.get("error"):
            return {"ok": False, "error": "触发热更新失败: %s" % res.get("error")}, 502
        end = time.time() + 25.0
        while time.time() < end:
            time.sleep(0.7)
            st = xwebd._request("GET", "/api/assistant/status", timeout=5)
            if (isinstance(st, dict) and not st.get("error") and st.get("running")
                    and st.get("state") == "Idle"
                    and (not latest or _ver_cmp(st.get("version"), latest) >= 0)):
                return {"ok": True, "component": "sair", "version": st.get("version", latest),
                        "message": "sair 热更新完成"}
        return {"ok": False, "error": "sair 热更新等待超时"}, 504

    mf = json.loads(_repo_root_http_get("plugins/xclock/manifest.json", timeout=12).decode("utf-8", "replace"))
    files = mf.get("files") or []
    if not files:
        return {"ok": False, "error": "时钟更新清单为空"}, 502
    for f in files:
        path = f.get("path") if isinstance(f, dict) else None
        remote = f.get("remote") if isinstance(f, dict) else None
        if not path or not remote:
            continue
        data = _repo_root_http_get(path, timeout=30)
        up = _xwebd_upload_plugin_file(xwebd, remote, data, timeout=60)
        if not up or up.get("error"):
            return {"ok": False, "error": "上传时钟文件失败 %s: %s" % (remote, (up or {}).get("error", "unknown"))}, 502
    r = xwebd._request("POST", "/api/clock/update", data={}, timeout=15)
    if isinstance(r, dict) and r.get("error"):
        return {"ok": False, "error": "时钟更新失败: %s" % r.get("error")}, 502
    try:
        _xwebd_upload_plugin_file(xwebd, "plugins/xclock.json",
                                  json.dumps(mf, ensure_ascii=False, indent=2).encode("utf-8"),
                                  timeout=30)
    except Exception:
        pass
    time.sleep(2.5)
    launcher_updated = bool(isinstance(r, dict) and r.get("launcher_updated"))
    reboot_required = bool(isinstance(r, dict) and r.get("reboot_required"))
    msg = "xclock 更新完成并重启" + ("；launcher 已更新，需重启设备后生效" if launcher_updated else "")
    return {"ok": True, "component": "xclock", "version": mf.get("version", ""),
            "launcher_updated": launcher_updated, "reboot_required": reboot_required,
            "message": msg}


@_api_route("GET", "/api/network/test")
@_requires_xwebd
def _api_network_test(handler, xwebd, body, query):
    host = ""
    if query and query.get("host"):
        host = str((query.get("host") or [""])[0])[:128]
    if not host:
        host = "github.com"
    return xwebd._request("GET", "/api/network/test?host=" + url_quote(host, safe=""), timeout=8)


@_api_route("POST", "/api/system/repair")
@_requires_xwebd
def _api_system_repair(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/system/repair", data={}, timeout=30)


@_api_route("POST", "/api/system/restore_stock")
@_requires_xwebd
def _api_system_restore_stock(handler, xwebd, body, query):
    logger.warning("恢复原版系统")
    return xwebd._request("POST", "/api/system/restore_stock", data=body or {"confirm": "restore"}, timeout=8)


@_api_route("GET", "/api/system/backup_config")
@_requires_xwebd
def _api_system_backup_config(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/system/backup_config", timeout=10)


@_api_route("POST", "/api/system/restore_config")
@_requires_xwebd
def _api_system_restore_config(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/system/restore_config", data=body or {}, timeout=10)


@_api_route("GET", "/api/assistant/live")
@_requires_xwebd
def _api_assistant_live(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/assistant/live", timeout=5)


@_api_route("GET", "/api/plugins/repo/settings")
def _api_plugins_repo_settings_get(handler, xwebd, body, query):
    return _plugin_repo_settings_public()


@_api_route("POST", "/api/plugins/repo/settings")
def _api_plugins_repo_settings_set(handler, xwebd, body, query):
    body = body if isinstance(body, dict) else {}
    mode = str(body.get("mode") or "direct").strip()
    custom = str(body.get("custom") or "").strip()
    if mode not in _GITHUB_PROXY_PRESET_MAP and mode != "custom":
        return {"ok": False, "error": "??? GitHub ????"}, 400
    if mode == "custom":
        if not custom:
            return {"ok": False, "error": "??????????"}, 400
        if not (custom.startswith("http://") or custom.startswith("https://")):
            return {"ok": False, "error": "???????? http:// ? https:// ??"}, 400
        if any(ch.isspace() for ch in custom):
            return {"ok": False, "error": "?????????????"}, 400
    else:
        # ????????????????????? custom
        if custom and not (custom.startswith("http://") or custom.startswith("https://")):
            custom = ""
    if not _save_plugin_proxy_settings(mode, custom):
        return {"ok": False, "error": "???????????? /data ?????"}, 500
    _clear_plugin_repo_cache()
    out = _plugin_repo_settings_public()
    out["saved"] = True
    return out


@_api_route("GET", "/api/plugins/repo")
def _api_plugins_repo(handler, xwebd, body, query):
    force = bool(query and query.get("refresh"))
    try:
        return _fetch_plugin_repo(force=force)
    except Exception as e:
        return {"ok": False, "error": "无法读取插件仓库: %s" % e, "plugins": []}, 502


@_api_route("GET", "/api/plugins/repo/asset")
def _api_plugins_repo_asset(handler, xwebd, body, query):
    rel = (query.get("path") or [""])[0] if query else ""
    try:
        data = _repo_http_get(rel, timeout=15)
    except ValueError as e:
        return {"error": str(e)}, 400
    except Exception as e:
        return {"error": "资源读取失败: %s" % e}, 502
    ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "public, max-age=3600")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except Exception:
        pass
    return _STREAM_SENTINEL


@_api_route("POST", "/api/plugins/repo/install")
@_requires_xwebd
def _api_plugins_repo_install(handler, xwebd, body, query):
    if not xwebd:
        return {"ok": False, "error": "设备未连接"}, 503
    pid = str((body or {}).get("id") or "").strip()
    if not pid:
        return {"ok": False, "error": "缺少插件 id"}, 400
    task_id = str((body or {}).get("task_id") or "").strip()[:64]
    if task_id and not all(c.isalnum() or c in "_-" for c in task_id):
        task_id = ""
    _plugin_install_progress_update(task_id, 2, "读取插件仓库")
    try:
        repo = _fetch_plugin_repo(force=False)
    except Exception as e:
        return {"ok": False, "error": "无法读取插件仓库: %s" % e}, 502
    plugin = next((p for p in repo.get("plugins", []) if p.get("id") == pid), None)
    if not plugin:
        return {"ok": False, "error": "仓库中未找到插件: %s" % pid}, 404
    ptype = plugin.get("type") or "xwplug"
    plugin_name = plugin.get("plugin_name") or pid
    _plugin_install_progress_update(task_id, 8, "准备安装 " + plugin_name)
    logger.info("远程插件安装: id=%s type=%s name=%s", pid, ptype, plugin_name)
    try:
        if ptype == "xwplug":
            rel = plugin.get("file")
            if not rel:
                return {"ok": False, "error": "插件仓库缺少 file 字段"}, 400
            _plugin_install_progress_update(task_id, 15, "下载插件包")
            data = _repo_http_get(rel, timeout=20)
            _plugin_install_progress_update(task_id, 45, "上传插件到设备")
            up = _xwebd_upload_plugin_file(xwebd, "xwplug-" + plugin_name, data)
            if not up or up.get("error"):
                return {"ok": False, "error": "上传插件失败: %s" % (up or {}).get("error", "unknown")}, 502
            _plugin_install_progress_update(task_id, 70, "安装插件到设备")
            ins = xwebd._request("POST", "/api/plugins/install",
                                 data={"name": plugin_name, "path": "/var/upgrade/xwplug-" + plugin_name},
                                 timeout=30)
            if not ins or ins.get("error"):
                return {"ok": False, "error": "安装插件失败: %s" % (ins or {}).get("error", "unknown")}, 502
            _plugin_install_progress_update(task_id, 100, "安装完成", True)
            return {"ok": True, "id": pid, "name": plugin_name, "type": ptype, "installed": True}

        if ptype == "eyes_style":
            bin_rel = plugin.get("plugin_binary") or ""
            if not bin_rel:
                return {"ok": False, "error": "表情包插件缺少 plugin_binary"}, 400
            data = _repo_http_get(bin_rel, timeout=20)
            up = _xwebd_upload_plugin_file(xwebd, "xwplug-" + plugin_name, data)
            if not up or up.get("error"):
                return {"ok": False, "error": "上传 eyes 插件失败: %s" % (up or {}).get("error", "unknown")}, 502
            ins = xwebd._request("POST", "/api/plugins/install",
                                 data={"name": plugin_name, "path": "/var/upgrade/xwplug-" + plugin_name},
                                 timeout=30)
            if not ins or ins.get("error"):
                return {"ok": False, "error": "安装 eyes 插件失败: %s" % (ins or {}).get("error", "unknown")}, 502

            _plugin_install_progress_update(task_id, 25, "读取插件清单")
            mf = plugin.get("manifest")
            if not isinstance(mf, dict):
                rel_m = plugin.get("manifest")
                mf = json.loads(_repo_http_get(rel_m, timeout=15).decode("utf-8")) if rel_m else {}
            style_id = mf.get("style_id") or plugin.get("style_id") or "karen"
            styles = mf.get("styles") if isinstance(mf.get("styles"), list) else []
            if not styles:
                styles = [{"id": style_id, "files": mf.get("files") or []}]
            files_total = 0
            for st in styles:
                files_total += len(st.get("files") or [])
            uploaded = 0
            errors = []
            uploaded_styles = []
            for st in styles:
                sid = st.get("id") or style_id
                sroot = st.get("root") or ("eyes/" + sid)
                files = st.get("files") or []
                if not files:
                    continue
                for f in files:
                    rel_f = f.get("path")
                    target = f.get("target") or rel_f
                    repo_rel = rel_f if (rel_f or "").startswith(pid + "/") else (pid + "/" + rel_f)
                    try:
                        blob = _repo_http_get(repo_rel, timeout=20)
                    except Exception as e:
                        errors.append("%s/%s 下载失败: %s" % (sid, target, e))
                        if len(errors) >= 3:
                            break
                        continue
                    up = _xwebd_upload_plugin_file(xwebd, sroot + "/" + target, blob, timeout=60)
                    if not up or up.get("error"):
                        errors.append("%s/%s 上传失败: %s" % (sid, target, (up or {}).get("error", "unknown")))
                        if len(errors) >= 3:
                            break
                    else:
                        uploaded += 1
                        _pct = 25 + int(60 * uploaded / max(files_total, 1))
                        _plugin_install_progress_update(task_id, _pct, "下载表情包文件 %d/%d" % (uploaded, files_total))
                if errors and len(errors) >= 3:
                    break
                list_text = "\n".join(str(f.get("target") or f.get("path")) for f in files) + "\n"
                up = _xwebd_upload_plugin_file(xwebd, sroot + "/files.list",
                                               list_text.encode("utf-8"), timeout=30)
                if not up or up.get("error"):
                    errors.append("%s/files.list 写入失败: %s" % (sid, (up or {}).get("error", "unknown")))
                else:
                    uploaded_styles.append(sid)
            if errors:
                return {
                    "ok": False,
                    "error": "表情包文件写入失败: %s" % "; ".join(errors[:3]),
                    "uploaded": uploaded,
                }, 502
            if not uploaded_styles:
                return {"ok": False, "error": "manifest 缺少表情包文件列表"}, 400
            apply_style = style_id if style_id in uploaded_styles else uploaded_styles[0]
            _plugin_install_progress_update(task_id, 90, "应用表情包")
            apply_r = xwebd._request("POST", "/api/plugin/eyes/apply",
                                     data={"style": apply_style}, timeout=30)
            if not apply_r or apply_r.get("error"):
                return {"ok": False, "error": "应用表情包失败: %s" % (apply_r or {}).get("error", "unknown")}, 502
            _plugin_install_progress_update(task_id, 100, "安装完成", True)
            return {
                "ok": True, "id": pid, "name": plugin_name, "type": ptype,
                "style": apply_style, "styles": uploaded_styles,
                "files": uploaded + len(uploaded_styles), "apply": apply_r,
            }

        if ptype == "sticker_pack":
            mf = plugin.get("manifest")
            if not isinstance(mf, dict):
                rel_m = plugin.get("manifest")
                mf = json.loads(_repo_http_get(rel_m, timeout=15).decode("utf-8")) if rel_m else {}
            install_root = mf.get("install_root") or ("stickers/" + (mf.get("style_id") or pid))
            files = list(mf.get("files") or [])
            if not files:
                for pack in (mf.get("sticker_packs") or []):
                    for st in (pack.get("stickers") or []):
                        rel_f = st.get("path")
                        if rel_f:
                            files.append({"path": rel_f, "target": rel_f.rsplit("/", 1)[-1]})
            if not files:
                return {"ok": False, "error": "manifest 缺少表情包文件列表"}, 400
            files_total = len(files)
            _plugin_install_progress_update(task_id, 10, "下载表情包资源")
            uploaded = 0
            errors = []
            targets = []
            for f in files:
                rel_f = f.get("path")
                target = f.get("target") or str(rel_f or "").rsplit("/", 1)[-1]
                repo_rel = rel_f if str(rel_f or "").startswith(pid + "/") else (pid + "/" + str(rel_f or ""))
                try:
                    blob = _repo_http_get(repo_rel, timeout=20)
                except Exception as e:
                    errors.append("%s 下载失败: %s" % (target, e))
                    if len(errors) >= 3:
                        break
                    continue
                up = _xwebd_upload_plugin_file(xwebd, install_root + "/" + target, blob, timeout=60)
                if not up or up.get("error"):
                    errors.append("%s 上传失败: %s" % (target, (up or {}).get("error", "unknown")))
                    if len(errors) >= 3:
                        break
                else:
                    uploaded += 1
                    _pct = 10 + int(78 * uploaded / max(files_total, 1))
                    _plugin_install_progress_update(task_id, _pct, "下载表情包资源 %d/%d" % (uploaded, files_total))
                    targets.append(target)
            if errors:
                return {
                    "ok": False,
                    "error": "表情包文件写入失败: %s" % "; ".join(errors[:3]),
                    "uploaded": uploaded,
                }, 502
            list_text = "\n".join(targets) + "\n"
            up = _xwebd_upload_plugin_file(xwebd, install_root + "/files.list",
                                           list_text.encode("utf-8"), timeout=30)
            if not up or up.get("error"):
                return {"ok": False, "error": "写入 files.list 失败: %s" % (up or {}).get("error", "unknown")}, 502
            _plugin_install_progress_update(task_id, 100, "安装完成", True)
            return {
                "ok": True, "id": pid, "name": plugin_name, "type": ptype,
                "installed": True, "files": uploaded + 1, "root": install_root,
            }

        return {"ok": False, "error": "不支持的插件类型: %s" % ptype}, 400
    except Exception as e:
        _plugin_install_progress_update(locals().get("task_id", ""), 100, "安装失败", True, str(e))
        logger.exception("远程插件安装异常: %s", e)
        return {"ok": False, "error": "安装异常: %s" % e}, 500


@_api_route("GET", "/api/plugin/eyes/status")
@_requires_xwebd
def _api_plugin_eyes_status(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/plugin/eyes/status")


@_api_route("POST", "/api/plugin/eyes/apply")
@_requires_xwebd
def _api_plugin_eyes_apply(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/eyes/apply", data=body or {})


@_api_route("POST", "/api/plugin/eyes/reset")
@_requires_xwebd
def _api_plugin_eyes_reset(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/eyes/reset", data=body or {})


@_api_route("POST", "/api/plugin/eyes/delete")
@_requires_xwebd
def _api_plugin_eyes_delete(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/plugin/eyes/delete", data=body or {})


def _scan_local_plugins():
    """扫描本仓库已构建的插件包 + 源码目录自述文本(xwplug_<name>.txt)

    Returns:
        dict: {"plugins": [{name, cn, desc, detail, size_kb, mtime}], "error": ...}
    """
    base = os.path.dirname(os.path.abspath(__file__))
    build_dir = os.path.join(base, "..", "device", "xwebd", "build", "plugins")
    src_dir = os.path.join(base, "..", "device", "xwebd", "plugins")
    if not os.path.isdir(build_dir):
        return {"error": "未找到已构建的插件目录（device/xwebd/build/plugins），请先运行 build_plugins.sh"}
    fallback_meta = {
        "wakecfg": ("唤醒词设置", "远程读取/修改唤醒词与阈值（设备网页 :8090 已内置入口）",
                    "主唤醒词、主阈值、自定义唤醒词及各自阈值；修改写入设备配置，重启后生效。"),
        "eyes":    ("凯伦像素眼", "凯伦风像素眼睛风格包管理，支持应用/恢复原厂动画",
                    "管理 /var/upgrade/eyes 下的眼睛风格包，通过合并目录挂载覆盖 SWF，不修改只读分区。"),
        "files":   ("文件管理", "文件列表/删除/批量清理", ""),
        "procs":   ("进程管理", "进程清单查看与启停控制", ""),
        "usb":     ("USB 模式", "USB 存储模式查询与重选、存储卡开关", ""),
        "lights":  ("灯控管理", "屏幕背光/呼吸灯/按键背光控制", ""),
        "battery": ("电池守护", "电池采样记录 + 低电关机守护", ""),
        "demo":    ("框架演示", "插件框架演示与崩溃隔离测试", ""),
    }
    result = []
    for fn in sorted(os.listdir(build_dir)):
        if not fn.startswith("xwplug-"):
            continue
        name = fn[len("xwplug-"):]
        bin_path = os.path.join(build_dir, fn)
        fb = fallback_meta.get(name)
        info = {
            "name": name,
            "cn": fb[0] if fb else name,
            "desc": fb[1] if fb else "暂无中文介绍",
            "detail": fb[2] if fb else "",
            "size_kb": round(os.path.getsize(bin_path) / 1024, 1),
        }
        txt_path = os.path.join(src_dir, "xwplug_%s.txt" % name)
        if os.path.exists(txt_path):
            try:
                with open(txt_path, "r", encoding="utf-8") as f:
                    detail_lines = []
                    in_detail = False
                    for line in f:
                        line = line.rstrip("\r\n")
                        if line.startswith("名称:"):
                            info["cn"] = line[3:].strip()
                        elif line.startswith("简介:"):
                            info["desc"] = line[3:].strip()
                        elif line.startswith("详情:"):
                            in_detail = True
                            rest = line[3:].strip()
                            if rest:
                                detail_lines.append(rest)
                        elif in_detail and line.strip():
                            detail_lines.append(line.strip())
                    info["detail"] = " ".join(detail_lines)
            except Exception as e:
                logger.warning("读取插件自述失败 %s: %s", txt_path, e)
        result.append(info)
    return {"plugins": result}


@_api_route("GET", "/api/plugins/local")
def _api_plugins_local(handler, xwebd, body, query):
    return _scan_local_plugins()


@_api_route("POST", "/api/plugins/install-local")
@_requires_xwebd
def _api_plugins_install_local(handler, xwebd, body, query):
    """从本仓库构建目录读取插件二进制, 上传设备并安装"""
    name = (body or {}).get("name", "")
    if not name or not name.replace("_", "").replace("-", "").isalnum():
        return {"error": "无效的插件名称"}, 400
    base = os.path.dirname(os.path.abspath(__file__))
    bin_path = os.path.join(base, "..", "device", "xwebd", "build", "plugins", "xwplug-" + name)
    if not os.path.exists(bin_path):
        return {"error": "本地不存在插件 xwplug-%s（请先构建）" % name}, 404
    with open(bin_path, "rb") as f:
        data = f.read()
    # 设备端 /api/files/upload 只收 multipart; octet-stream 走 /api/upload
    # (与 sair/xwebd 部署同通道), install 的 path 指向上传落点
    upload_r = xwebd._request("POST", "/api/upload",
                              body=data,
                              headers={"Content-Type": "application/octet-stream",
                                       "X-Filename": "xwplug-" + name},
                              timeout=60)
    if not upload_r or upload_r.get("error"):
        return {"error": "上传失败: " + (upload_r.get("error", "") if upload_r else "连接失败")}, 500
    install_r = xwebd._request("POST", "/api/plugins/install",
                               body=json.dumps({"name": name, "path": "/var/upgrade/xwplug-" + name}).encode(),
                               headers={"Content-Type": "application/json"},
                               timeout=30)
    if not install_r:
        return {"ok": True, "name": name}
    if install_r.get("error"):
        return {"error": "安装失败: " + install_r.get("error", "")}, 500
    logger.info("本地插件安装: %s (%d bytes)", name, len(data))
    return {"ok": True, "name": name}


@_api_route("GET", "/api/panel/logs/stream")
def _api_panel_logs_stream(handler, xwebd, body, query):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    try:
        logs = get_panel_logs(80)
        last_count = len(logs)
        for line in logs:
            data = json.dumps({"text": line}, ensure_ascii=False)
            handler.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
        handler.wfile.flush()
        while True:
            try:
                logs = get_panel_logs(80)
                current_count = len(logs)
                if current_count != last_count:
                    new_lines = logs[last_count:]
                    for line in new_lines:
                        data = json.dumps({"text": line}, ensure_ascii=False)
                        handler.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
                    handler.wfile.flush()
                    last_count = current_count
            except Exception:
                pass
            time.sleep(1)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return _STREAM_SENTINEL


@_api_route("GET", "/api/panel/logs")
def _api_panel_logs(handler, xwebd, body, query):
    lines_count = int(query.get("lines", [100])[0])
    lines_count = max(1, min(lines_count, 500))
    level = query.get("level", [""])[0]
    try:
        all_lines = get_panel_logs(500)
        if level:
            level_map = {"E": ["ERROR", "CRITICAL"], "W": ["WARNING"], "I": ["INFO"], "D": ["DEBUG"]}
            targets = level_map.get(level, [level])
            all_lines = [l for l in all_lines if any(t in l for t in targets)]
        result_lines = all_lines[-lines_count:] if len(all_lines) > lines_count else all_lines
        return {"lines": result_lines, "source": "panel"}
    except Exception as e:
        logger.error("读取Panel日志失败: %s", e)
        return {"error": str(e)}, 500


@_api_route("POST", "/api/panel/logs/clean")
def _api_panel_logs_clean(handler, xwebd, body, query):
    try:
        log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.log")
        if os.path.exists(log_path):
            with open(log_path, "w", encoding="utf-8") as f:
                pass
        logger.info("Panel日志已清理")
        return {"ok": True}
    except Exception as e:
        logger.error("清理Panel日志失败: %s", e)
        return {"error": str(e)}, 500


@_api_route("POST", "/api/logs/clean")
@_requires_xwebd
def _api_logs_clean(handler, xwebd, body, query):
    source = query.get("source", ["0"])[0] if query else "0"
    url = "/api/logs/clean"
    if source and source != "0":
        url += "?source=" + source
    logger.info("清理设备端日志: source=%s", source)
    return xwebd._request("POST", url)


@_api_route("GET", "/api/logs")
@_requires_xwebd
def _api_logs(handler, xwebd, body, query):
    lines = int(query.get("lines", [100])[0])
    lines = max(1, min(lines, 500))
    level = query.get("level", [""])[0]
    source = query.get("source", ["0"])[0]
    url = f"/api/logs?lines={lines}"
    if level:
        url += f"&level={level}"
    if source and source != "0":
        url += f"&source={source}"
    return xwebd._request("GET", url)


@_api_route("GET", "/api/device/logs/stream")
def _api_device_logs_stream(handler, xwebd, body, query):
    if not xwebd:
        return {"error": "xwebd not connected"}, 503
    source = query.get("source", ["0"])[0] if query else "0"
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    last_line_count = 0
    fail_count = 0
    try:
        while True:
            url = "/api/logs?lines=100"
            if source and source != "0":
                url += f"&source={source}"
            result = xwebd._request("GET", url, timeout=3)
            if result and "error" not in result:
                fail_count = 0
                logs = result.get("logs", [])
                current_count = len(logs)
                if current_count > last_line_count and last_line_count > 0:
                    new_logs = logs[last_line_count:]
                    for log_entry in new_logs:
                        data = json.dumps(log_entry, ensure_ascii=False)
                        handler.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                    handler.wfile.flush()
                elif last_line_count == 0 and current_count > 0:
                    handler.wfile.write(f"data: {json.dumps({'type': 'init', 'count': current_count}, ensure_ascii=False)}\n\n".encode("utf-8"))
                    handler.wfile.flush()
                last_line_count = current_count
            else:
                fail_count += 1
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
            time.sleep(5 if fail_count < 3 else 15)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    except Exception as e:
        logger.debug("设备日志SSE断开: %s", e)
    return _STREAM_SENTINEL


@_api_route("GET", "/api/processes")
@_requires_xwebd
def _api_processes(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/processes")


@_api_route("POST", "/api/processes/control")
@_requires_xwebd
def _api_processes_control(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/processes/control", data=body)


@_api_route("GET", "/api/usb/mode")
@_requires_xwebd
def _api_usb_mode(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/usb/mode")


@_api_route("POST", "/api/usb/mode")
@_requires_xwebd
def _api_usb_mode_set(handler, xwebd, body, query):
    return xwebd._request("POST", "/api/usb/mode", data=body)


@_api_route("GET", "/api/xwebd/diag")
@_requires_xwebd
def _api_xwebd_diag(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/diag")


@_api_route("GET", "/api/xwebd/version")
@_requires_xwebd
def _api_xwebd_version(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/version")


@_api_route("GET", "/api/local-versions")
def _api_local_versions(handler, xwebd, body, query):
    import re
    result = {}
    base = os.path.dirname(os.path.abspath(__file__))
    device_dir = os.path.join(base, "..", "device")
    xwebd_vh = os.path.join(device_dir, "xwebd", "build", "version.h")
    if not os.path.exists(xwebd_vh):
        xwebd_vh = os.path.join(device_dir, "xwebd", "prebuilt", "version.h")
    if os.path.exists(xwebd_vh):
        with open(xwebd_vh, "r") as f:
            m = re.search(r'XWEBD_VERSION\s+"([^"]+)"', f.read())
            if m:
                result["xwebd"] = m.group(1)
    sair_vh = os.path.join(device_dir, "assistant", "build", "version.h")
    if not os.path.exists(sair_vh):
        sair_vh = os.path.join(device_dir, "assistant", "prebuilt", "version.h")
    if os.path.exists(sair_vh):
        with open(sair_vh, "r") as f:
            m = re.search(r'XIAOZHI_VERSION\s+"([^"]+)"', f.read())
            if m:
                result["assistant"] = m.group(1)
    return result


@_api_route("GET", "/api/assistant/diag")
@_requires_xwebd
def _api_assistant_diag(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/assistant/diag")


@_api_route("GET", "/api/assistant/env")
@_requires_xwebd
def _api_assistant_env(handler, xwebd, body, query):
    return xwebd._request("GET", "/api/assistant/env")


@_api_route("GET", "/api/assistant/config")
@_requires_xwebd
def _api_assistant_config_get(handler, xwebd, body, query):
    return xwebd.get_assistant_config()


@_api_route("GET", "/api/xwebd/config")
@_requires_xwebd
def _api_xwebd_config_get(handler, xwebd, body, query):
    return xwebd.get_config()


@_api_route("GET", "/api/config")
def _api_config_get(handler, xwebd, body, query):
    if not xwebd:
        return {"error": "Not connected"}, 503
    result = xwebd.get_assistant_config()
    xwebd_cfg = xwebd.get_config()
    if "error" not in xwebd_cfg:
        result.update(xwebd_cfg)
    return result


@_api_route("PUT", "/api/config")
def _api_config_put(handler, xwebd, body, query):
    if not xwebd:
        return {"error": "Not connected"}, 503
    assistant_fields = {}
    xwebd_fields = {}
    if body:
        for k in ("ws_url", "ws_token"):
            if k in body:
                assistant_fields[k] = body[k]
        if "log_level" in body:
            xwebd_fields["log_level"] = body["log_level"]
        if "upload_max_mb" in body:
            v, err = _validate_int_range(body["upload_max_mb"], "upload_max_mb", 1, 100)
            if err:
                return {"error": err}, 400
            xwebd_fields["upload_max_mb"] = v
    result = {"ok": True}
    logger.info("更新配置: assistant_fields=%s, xwebd_fields=%s", list(assistant_fields.keys()), list(xwebd_fields.keys()))
    if assistant_fields:
        r = xwebd.set_assistant_config(assistant_fields)
        if "error" in r:
            result = r
    if xwebd_fields:
        r = xwebd.set_config(xwebd_fields)
        if "error" in r:
            result = r
    return result


@_api_route("PUT", "/api/assistant/config")
@_requires_xwebd
def _api_assistant_config_put(handler, xwebd, body, query):
    return xwebd.set_assistant_config(body or {})


@_api_route("PUT", "/api/xwebd/config")
@_requires_xwebd
def _api_xwebd_config_put(handler, xwebd, body, query):
    return xwebd._request("PUT", "/api/config", data=body)


@_api_route("POST", "/api/reboot")
@_requires_xwebd
def _api_reboot(handler, xwebd, body, query):
    logger.warning("重启设备")
    return xwebd.reboot()


@_api_route("POST", "/api/poweroff")
@_requires_xwebd
def _api_poweroff(handler, xwebd, body, query):
    logger.warning("关机")
    return xwebd._request("POST", "/api/poweroff")


@_api_route("POST", "/api/assistant/upgrade")
@_requires_xwebd
def _api_assistant_upgrade(handler, xwebd, body, query):
    from adb_manager import _find_sair_binary
    binary_path = _find_sair_binary()
    if not binary_path:
        return {"error": "sair 二进制文件不存在，请先编译"}, 404
    method = "hot"
    if body and body.get("method") == "cold":
        method = "cold"
    logger.info("更新助手: binary=%s, method=%s", binary_path, method)
    with open(binary_path, "rb") as f:
        binary_data = f.read()
    upload_r = xwebd._request("POST", "/api/upload",
                               body=binary_data,
                               headers={"Content-Type": "application/octet-stream",
                                        "X-Filename": "sair_new"},
                               timeout=30)
    if not upload_r or upload_r.get("error"):
        return {"error": "上传sair文件失败: " + (upload_r.get("error", "") if upload_r else "连接失败")}, 500
    time.sleep(1)
    r = xwebd.upgrade_assistant(method)
    if r and r.get("ok"):
        resp_method = r.get("method", "hot_update")
        if resp_method == "cold_update":
            return {"ok": True, "method": "cold_update", "rebooting": True}
        return {"ok": True, "method": "hot_update"}
    if not r:
        return {"ok": True, "method": "hot_update"}
    return r


@_api_route("POST", "/api/assistant/wakeup")
@_requires_xwebd
def _api_assistant_wakeup(handler, xwebd, body, query):
    logger.info("唤醒助手")
    return xwebd.wakeup_assistant()


@_api_route("POST", "/api/assistant/abort")
@_requires_xwebd
def _api_assistant_abort(handler, xwebd, body, query):
    logger.info("中止对话")
    return xwebd.abort_assistant()


@_api_route("POST", "/api/assistant/activate")
@_requires_xwebd
def _api_assistant_activate(handler, xwebd, body, query):
    logger.info("激活助手")
    r = xwebd.activate_assistant()
    if r and (r.get("ok") or r.get("code") == 0):
        return {"ok": True, "message": r.get("msg", "ok")}
    if not r:
        return {"error": "连接失败"}, 502
    return {"error": r.get("msg", r.get("error", "激活失败"))}, 500


@_api_route("POST", "/api/wakeup")
@_requires_xwebd
def _api_wakeup(handler, xwebd, body, query):
    logger.info("唤醒助手")
    return xwebd.wakeup_assistant()


@_api_route("POST", "/api/abort")
@_requires_xwebd
def _api_abort(handler, xwebd, body, query):
    logger.info("中止对话")
    return xwebd.abort_assistant()


@_api_route("GET", "/api/files")
@_requires_xwebd
def _api_files_list(handler, xwebd, body, query):
    file_path = query.get("path", ["/var/upgrade"])[0] if query else "/var/upgrade"
    return xwebd.list_files(file_path)


@_api_route("GET", "/api/files/download")
@_requires_xwebd
def _api_files_download(handler, xwebd, body, query):
    file_path = query.get("path", [""])[0] if query else ""
    if not file_path:
        return {"error": "path parameter required"}, 400
    logger.info("下载设备文件: %s", file_path)
    try:
        url = f"http://{xwebd.host}:{xwebd.port}/api/files/download?path={url_quote(file_path, safe='')}"
        req = Request(url)
        with urlopen(req, timeout=30) as resp:
            content_type = resp.headers.get("Content-Type", "application/octet-stream")
            handler.send_response(200)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(file_path)}"')
            data = resp.read()
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
    except HTTPError as e:
        # 设备端拒绝(如 400 越权路径): 透传状态码
        try:
            err = json.loads(e.read().decode("utf-8"))
            if not isinstance(err, dict):
                err = {}
        except Exception:
            err = {}
        err.setdefault("error", f"HTTP {e.code}")
        return err, e.code
    except Exception as e:
        return {"error": str(e)}, 500
    return _STREAM_SENTINEL


@_api_route("DELETE", "/api/files/download")
@_requires_xwebd
def _api_files_delete(handler, xwebd, body, query):
    file_path = query.get("path", [""])[0] if query else ""
    if not file_path:
        return {"error": "path parameter required"}, 400
    logger.info("删除设备文件: %s", file_path)
    return xwebd._request("DELETE", f"/api/files/download?path={url_quote(file_path, safe='')}")


@_api_route("POST", "/api/files/cleanup")
@_requires_xwebd
def _api_files_cleanup(handler, xwebd, body, query):
    logger.info("清理设备临时文件")
    return xwebd.cleanup()


@_api_route("POST", "/api/files/upload")
@_requires_xwebd
def _api_files_upload(handler, xwebd, body, query):
    target_path = query.get("path", ["/var/upgrade"])[0] if query else "/var/upgrade"
    content_type = handler.headers.get('Content-Type', '')
    if 'multipart/form-data' in content_type:
        parsed = _parse_multipart(handler.headers, handler.rfile)
        if not parsed or not parsed["filename"] or not parsed["data"]:
            return {"error": "no file in form"}, 400
        upload_data = parsed["data"]
        filename = parsed["filename"]
        logger.info("文件上传到设备: %s -> %s", filename, target_path)
        url = f"http://{xwebd.host}:{xwebd.port}/api/files/upload?path={url_quote(target_path, safe='')}"
        req = Request(url, data=upload_data, headers={'Content-Type': 'application/octet-stream', 'X-Filename': filename})
        try:
            with urlopen(req, timeout=60) as resp:
                resp_data = json.loads(resp.read())
                return resp_data
        except Exception as e:
            return {"ok": False, "error": str(e)}, 500
    else:
        return {"error": "multipart/form-data required"}, 400


@_api_route("POST", "/api/assistant/smart-deploy")
@_requires_xwebd
def _api_assistant_smart_deploy(handler, xwebd, body, query):
    from adb_manager import _find_sair_binary
    binary_path = _find_sair_binary()
    if not binary_path:
        return {"error": "sair 二进制文件不存在，请先编译"}, 404
    logger.info("智能部署助手: binary=%s", binary_path)
    with open(binary_path, "rb") as f:
        binary_data = f.read()
    upload_r = xwebd._request("POST", "/api/upload",
                               body=binary_data,
                               headers={"Content-Type": "application/octet-stream",
                                        "X-Filename": "sair_new"},
                               timeout=30)
    if not upload_r or upload_r.get("error"):
        return {"error": "上传sair文件失败: " + (upload_r.get("error", "") if upload_r else "连接失败")}, 500
    time.sleep(2)
    deploy_r = xwebd.deploy_assistant("/var/upgrade/sair_new")
    logger.info("部署助手结果: %s", deploy_r)
    if deploy_r and deploy_r.get("ok"):
        method = deploy_r.get("method", "deploy")
        rebooting = method != "hot_update"
        return {"ok": True, "method": method, "rebooting": rebooting}
    if not deploy_r:
        return {"ok": True, "method": "deploy", "rebooting": True}
    err_str = str(deploy_r.get("error", "")).lower()
    if any(kw in err_str for kw in ["connection", "timed out", "reset", "refused", "broken", "errno"]):
        return {"ok": True, "method": "deploy", "rebooting": True}
    return deploy_r


@_api_route("POST", "/api/assistant/deploy")
@_requires_xwebd
def _api_assistant_deploy(handler, xwebd, body, query):
    file_path = body.get("path", "/var/upgrade/sair_new") if body else "/var/upgrade/sair_new"
    logger.info("部署助手: path=%s", file_path)
    return xwebd.deploy_assistant(file_path)


@_api_route("POST", "/api/assistant/update")
@_requires_xwebd
def _api_assistant_update(handler, xwebd, body, query):
    from adb_manager import _find_sair_binary
    binary_path = _find_sair_binary()
    if not binary_path:
        return {"error": "sair 二进制文件不存在，请先编译"}, 404
    logger.info("冷更新助手: binary=%s", binary_path)
    with open(binary_path, "rb") as f:
        binary_data = f.read()
    upload_r = xwebd._request("POST", "/api/upload",
                               body=binary_data,
                               headers={"Content-Type": "application/octet-stream",
                                        "X-Filename": "sair_new"},
                               timeout=30)
    if not upload_r or upload_r.get("error"):
        return {"error": "上传sair文件失败: " + (upload_r.get("error", "") if upload_r else "连接失败")}, 500
    time.sleep(1)
    r = xwebd.update_assistant("/var/upgrade/sair_new")
    if r and r.get("ok"):
        return {"ok": True, "rebooting": True}
    if not r:
        return {"ok": True, "rebooting": True}
    err_str = str(r.get("error", "")).lower()
    if any(kw in err_str for kw in ["connection", "timed out", "reset", "refused", "broken", "errno", "unfinished"]):
        return {"ok": True, "rebooting": True}
    return r


@_api_route("POST", "/api/assistant/uninstall")
@_requires_xwebd
def _api_assistant_uninstall(handler, xwebd, body, query):
    logger.info("卸载助手")
    status = xwebd.get_assistant_status()
    if status and not status.get("installed"):
        return {"ok": True, "message": "助手未安装,无需卸载"}
    r = xwebd.uninstall_assistant()
    if r and r.get("ok"):
        return {"ok": True}
    if not r:
        err_str = ""
    else:
        err_str = str(r.get("error", "")).lower()
    if any(kw in err_str for kw in ["connection", "timed out", "reset", "refused", "broken", "errno", "unfinished"]):
        return {"ok": True, "rebooting": True}
    if not r:
        return {"ok": True}
    return r


@_api_route("GET", "/api/assistant/status")
@_requires_xwebd
def _api_assistant_status(handler, xwebd, body, query):
    status = xwebd.get_assistant_status()
    if status and not status.get("error"):
        config = xwebd.get_assistant_config()
        if config and not config.get("error"):
            for key in ["listen_timeout", "session_timeout", "wakeup_cooldown", "ws_ping_interval"]:
                if key in config:
                    status[key] = config[key]
    return status


@_api_route("GET", "/api/plugins/repo/install/progress")
def _api_plugins_repo_install_progress(handler, xwebd, body, query):
    tid = query.get("task_id", [""])[0] if query else ""
    with _plugin_install_progress_lock:
        info = _plugin_install_progress.get(tid)
        if not info:
            return {"ok": True, "progress": 0, "status": "等待开始", "done": False}
        out = dict(info)
        out["ok"] = True
        return out


@_api_route("GET", "/api/upload-progress")
@_requires_xwebd
def _api_upload_progress(handler, xwebd, body, query):
    uid = query.get("upload_id", [""])[0] if query else ""
    with _upload_progress_lock:
            _upload_progress[upload_id] = {"progress": 0, "status": "error", "error": "No file found"}
    return info


@_api_route("GET", "/api/adb/devices")
def _api_adb_devices(handler, xwebd, body, query):
    if not is_adb_available():
        return {"error": get_adb_status()["error"], "adb_available": False}, 503
    devices = detect_devices()
    result = []
    for d in devices:
        info = {"serial": d["serial"], "model": d.get("model", "unknown"),
                "state": d.get("state", "unknown")}
        if "device" in d:
            info["device"] = d["device"]
        info["xwebd_installed"] = is_xwebd_installed(d["serial"])
        info["xwebd_status"] = check_xwebd_status(d["serial"])
        info["ip"] = get_device_ip(d["serial"])
        info["initialized"] = is_device_initialized(d["serial"])
        result.append(info)
    return {"adb_available": True, "devices": result}


@_api_route("GET", "/api/adb/check")
def _api_adb_check(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    if not is_adb_available():
        return {"adb_available": False}
    return {
        "adb_available": True,
        "xwebd_installed": is_xwebd_installed(serial),
        "xwebd_status": check_xwebd_status(serial),
        "ip": get_device_ip(serial),
    }


@_api_route("GET", "/api/adb/init-status")
def _api_adb_init_status(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    if not is_adb_available():
        return {"adb_available": False}
    result = is_device_initialized(serial)
    result["adb_available"] = True
    return result


@_api_route("POST", "/api/adb/init-device")
def _api_adb_init_device(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    logger.info("初始化设备: serial=%s", serial)
    r = init_device(serial)
    if r["ok"]:
        return {"ok": True, "details": r}
    return {"error": r.get("error", "init failed")}, 500


@_api_route("POST", "/api/deploy/xwebd")
def _api_deploy_xwebd(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    binary_path = body.get("binary_path") if body else None
    logger.info("通过ADB部署xwebd: serial=%s", serial)
    r = deploy_xwebd(serial, binary_path)
    if r["ok"]:
        fwd = setup_forward(serial)
        ip = get_device_ip(serial)
        return {"ok": True, "ip": ip, "forward": fwd}
    return {"error": r.get("error", "deploy failed")}, 500


@_api_route("POST", "/api/xwebd/update")
def _api_xwebd_update(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    binary_path = body.get("binary_path") if body else None
    logger.info("通过ADB更新xwebd: serial=%s", serial)
    r = update_xwebd(serial, binary_path)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "update failed")}, 500


@_api_route("POST", "/api/xwebd/upload-update")
def _api_xwebd_upload_update(handler, xwebd, body, query):
    logger.info("通过ADB上传更新xwebd")
    if not is_adb_available():
        return {"error": get_adb_status()["error"]}, 503
    content_type = handler.headers.get('Content-Type', '')
    if 'multipart/form-data' in content_type:
        parsed = _parse_multipart(handler.headers, handler.rfile)
        if not parsed or not parsed["filename"] or not parsed["data"]:
            return {"error": "no file in form"}, 400
        import tempfile
        tmp_dir = tempfile.mkdtemp(prefix="xiaozhi_xwebd_")
        tmp_path = os.path.join(tmp_dir, "xwebd")
        with open(tmp_path, "wb") as f:
            f.write(parsed["data"])
        serial = parsed["fields"].get("serial")
        r = update_xwebd(serial, tmp_path)
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass
    else:
        serial = body.get("serial") if body else None
        binary_path = body.get("binary_path") if body else None
        r = update_xwebd(serial, binary_path)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "update failed")}, 500


@_api_route("POST", "/api/xwebd/wireless-update")
@_requires_xwebd
def _api_xwebd_wireless_update(handler, xwebd, body, query):
    logger.info("无线模式更新xwebd(冷更新)")
    from adb_manager import _find_xwebd_binary
    binary_path = _find_xwebd_binary()
    if not binary_path:
        return {"error": "xwebd二进制文件不存在，请先编译"}, 404
    with open(binary_path, "rb") as f:
        binary_data = f.read()
    r = xwebd._request("POST", "/api/upload", body=binary_data,
                        headers={"Content-Type": "application/octet-stream",
                                 "X-Filename": "xwebd_new"})
    if not r or r.get("error"):
        return {"error": "上传xwebd_new失败: " + (r.get("error", "") if r else "连接失败")}, 500
    time.sleep(1)
    update_body = json.dumps({"method": "cold"}).encode()
    r2 = xwebd._request("POST", "/api/self-update",
                         body=update_body,
                         headers={"Content-Type": "application/json"})
    if not r2:
        return {"ok": True, "rebooting": True}
    if r2.get("error"):
        return {"error": "自更新失败: " + r2.get("error", "")}, 500
    return {"ok": True, "rebooting": True}


@_api_route("POST", "/api/xwebd/remove")
def _api_xwebd_remove(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    logger.info("通过ADB移除xwebd: serial=%s", serial)
    r = remove_xwebd(serial)
    if r["ok"]:
        return r
    return {"error": r.get("error", "remove failed")}, 500


@_api_route("POST", "/api/xwebd/restart")
def _api_xwebd_restart(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    logger.info("通过ADB重启xwebd: serial=%s", serial)
    r = restart_xwebd(serial)
    if r["ok"]:
        return r
    return {"error": r.get("error", "restart failed")}, 500


@_api_route("POST", "/api/adb/forward")
def _api_adb_forward_post(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    logger.info("设置ADB端口转发: serial=%s", serial)
    return setup_forward(serial)


@_api_route("GET", "/api/adb/device-info")
def _api_adb_device_info(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    return get_device_info(serial)


@_api_route("GET", "/api/adb/sair-status")
def _api_adb_sair_status(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    status = check_sair_status(serial)
    xwebd_status = check_xwebd_status(serial)
    return {"ok": True, "sair": status, "xwebd": xwebd_status}


@_api_route("POST", "/api/adb/deploy-sair")
def _api_adb_deploy_sair(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    binary_path = body.get("binary_path") if body else None
    mode = body.get("mode", "cold") if body else "cold"
    logger.info("通过ADB部署sair: serial=%s, mode=%s", serial, mode)
    if mode == "hot":
        r = hot_update_sair(serial, binary_path)
    else:
        r = deploy_sair(serial, binary_path)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "deploy failed")}, 500


@_api_route("POST", "/api/adb/uninstall-sair")
def _api_adb_uninstall_sair(handler, xwebd, body, query):
    from adb_manager import uninstall_sair
    serial = body.get("serial") if body else None
    r = uninstall_sair(serial)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "uninstall failed")}, 500


@_api_route("POST", "/api/adb/reboot")
def _api_adb_reboot(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    r = reboot_device(serial)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "reboot failed")}, 500


@_api_route("POST", "/api/adb/poweroff")
def _api_adb_poweroff(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    r = poweroff_device(serial)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "poweroff failed")}, 500


@_api_route("POST", "/api/adb/factory-reset")
def _api_adb_factory_reset(handler, xwebd, body, query):
    serial = body.get("serial") if body else None
    r = factory_reset_device(serial)
    if r.get("ok"):
        return r
    return {"error": r.get("error", "factory reset failed")}, 500


@_api_route("GET", "/api/adb/logs")
def _api_adb_logs(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    log_type = query.get("type", ["all"])[0] if query else "all"
    lines = int(query.get("lines", [100])[0]) if query else 100
    return get_device_logs(serial, log_type, lines)


@_api_route("GET", "/api/adb/xwebd-env")
def _api_adb_xwebd_env(handler, xwebd, body, query):
    serial = query.get("serial", [None])[0] if query else None
    if not is_adb_available():
        return {"error": get_adb_status()["error"], "adb_available": False}, 503
    return check_xwebd_env(serial)


@_api_route("POST", "/api/emergency-nuke")
def _api_emergency_nuke(handler, xwebd, body, query):
    mode = body.get("mode", "adb") if body else "adb"
    serial = body.get("serial") if body else None
    host = body.get("host") if body else None

    progress_queue = queue.Queue()

    def adb_nuke_thread():
        from adb_manager import _find_adb, _adb
        adb_path = _find_adb()
        start_time = time.time()
        attempt = 0
        while time.time() - start_time < 600:
            attempt += 1
            progress_queue.put({"status": "polling", "attempt": attempt, "elapsed": round(time.time() - start_time, 1)})
            try:
                result = subprocess.run([adb_path, "devices"], capture_output=True, text=True, timeout=5)
                lines = result.stdout.strip().split('\n')
                for line in lines[1:]:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split('\t')
                    if len(parts) >= 2 and parts[1] == "device":
                        dev_serial = parts[0]
                        if serial and dev_serial != serial:
                            continue
                        progress_queue.put({"status": "detected", "serial": dev_serial, "attempt": attempt})
                        nuke_cmd = (
                            "killall sair 2>/dev/null; killall xwebd 2>/dev/null; "
                            "rm -f /var/upgrade/sair /var/upgrade/sair_new /var/upgrade/sair_old; "
                            "rm -f /var/upgrade/xwebd /var/upgrade/xwebd_new /var/upgrade/xwebd_old; "
                            "rm -f /var/upgrade/sair_boot.log /var/upgrade/xiaozhi.log; "
                            "rm -f /var/upgrade/boot_watchdog.sh /var/upgrade/xwebd_persist.conf; "
                            "rm -f /var/upgrade/test.sh /var/upgrade/subtitle_trace.sh /var/upgrade/subtitle_trace.log; "
                            "rm -rf /var/upgrade/sair_backup /var/upgrade/download; "
                            "rm -f /tmp/sair_status.json /tmp/sair_config.json /tmp/sair_cmd.json; "
                            "rm -f /tmp/sair_diag.json /tmp/sair_diag_request; "
                            "rm -rf /dev/shm/sair* /dev/shm/xwebd*; "
                            "echo NUKE_DONE"
                        )
                        r = _adb(["shell", nuke_cmd], serial=serial or dev_serial, timeout=10)
                        if r["ok"] and "NUKE_DONE" in (r["stdout"] or ""):
                            progress_queue.put({"status": "success", "method": "adb"})
                        else:
                            progress_queue.put({"status": "partial", "method": "adb", "detail": r.get("stderr", "")[:200]})
                        return
            except Exception:
                pass
            time.sleep(0.3)
        progress_queue.put({"status": "timeout"})

    def http_nuke_thread():
        start_time = time.time()
        attempt = 0
        port = 8080
        while time.time() - start_time < 600:
            attempt += 1
            progress_queue.put({"status": "polling", "attempt": attempt, "elapsed": round(time.time() - start_time, 1)})
            try:
                url = f"http://{host}:{port}/api/services"
                req = Request(url, method='GET')
                urlopen(req, timeout=2)
                progress_queue.put({"status": "detected", "host": host, "attempt": attempt})
                try:
                    uninstall_url = f"http://{host}:{port}/api/assistant/uninstall"
                    req = Request(uninstall_url, data=b'', method='POST')
                    req.add_header('Content-Type', 'application/json')
                    urlopen(req, timeout=5)
                except Exception:
                    pass
                try:
                    remove_url = f"http://{host}:{port}/api/xwebd/remove"
                    req = Request(remove_url, data=b'', method='POST')
                    req.add_header('Content-Type', 'application/json')
                    urlopen(req, timeout=5)
                except Exception:
                    pass
                try:
                    reboot_url = f"http://{host}:{port}/api/reboot"
                    req = Request(reboot_url, data=b'', method='POST')
                    req.add_header('Content-Type', 'application/json')
                    urlopen(req, timeout=5)
                except Exception:
                    pass
                progress_queue.put({"status": "success", "method": "http"})
                return
            except Exception:
                pass
            time.sleep(0.5)
        progress_queue.put({"status": "timeout"})

    if mode == "adb":
        t = threading.Thread(target=adb_nuke_thread, daemon=True)
    else:
        if not host:
            return {"error": "host required for HTTP mode"}, 400
        t = threading.Thread(target=http_nuke_thread, daemon=True)
    t.start()

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()

    try:
        while True:
            try:
                event = progress_queue.get(timeout=1)
                data = json.dumps(event, ensure_ascii=False)
                handler.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
                handler.wfile.flush()
                if event.get("status") in ("success", "partial", "timeout"):
                    break
            except queue.Empty:
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError):
        pass
    return _STREAM_SENTINEL


class ControlPanelHandler(BaseHTTPRequestHandler):
    """控制面板 HTTP 请求处理器

    继承自 BaseHTTPRequestHandler，处理所有来自前端页面的 HTTP 请求。
    主要职责：
    - 静态文件服务：返回 HTML/CSS/JS 文件
    - API 路由：将 /api/ 开头的请求路由到对应的处理逻辑
    - 请求代理：将设备控制请求转发到 xwebd 服务
    - 文件上传：处理 multipart/form-data 上传并代理到设备端
    """

    def log_message(self, format, *args):
        msg = format % args
        skip_paths = ['/api/panel/logs/stream', '/api/device/logs/stream',
                      '/api/logs?', '/api/panel/logs?',
                      '/api/status', '/api/assistant/status', '/api/services']
        for p in skip_paths:
            if p in msg:
                return
        logger.debug("%s - %s", self.client_address[0], msg)

    def handle_one_request(self):
        """覆盖基类方法，吞掉客户端在请求建立阶段即断开连接产生的异常。

        典型场景：浏览器/SSE 客户端在连接建立后立即断开（WinError 10053），
        基类会在读取请求行时抛出 ConnectionAbortedError，这里静默忽略以避免刷屏
        （main 分支实测修复，同步自成品仓库）。
        """
        try:
            super().handle_one_request()
        except (ConnectionAbortedError, BrokenPipeError, OSError):
            self.close_connection = True
        except Exception:
            self.close_connection = True

    def _send_json(self, data, status=200):
        """发送 JSON 格式的 HTTP 响应

        Args:
            data: 要序列化为 JSON 的数据（dict/list）
            status: HTTP 状态码，默认 200
        """
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, OSError):
            # 客户端(浏览器/SSE)在响应返回前已断开, 属正常情况, 静默忽略
            pass

    def _send_file(self, filepath, content_type):
        """发送静态文件作为 HTTP 响应

        Args:
            filepath: 文件的绝对路径
            content_type: 文件的 MIME 类型
        """
        with open(filepath, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        """读取并解析 HTTP 请求体中的 JSON 数据

        Returns:
            dict: 解析后的 JSON 数据，无请求体时返回空字典；
            None: 请求体存在但不是合法 JSON（调用处应回 400）
        """
        length = int(self.headers.get("Content-Length", 0))
        if length > 0:
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                return None
        return {}

    def do_GET(self):
        """处理 GET 请求

        路由规则：
        - / 或 /index.html → 返回前端主页面
        - /style.css → 返回样式文件
        - /app.js → 返回前端脚本
        - /api/* → 转发到 API 处理器
        - 其他 → 返回 404
        """
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/" or path == "/index.html":
            try:
                with open(os.path.join(STATIC_DIR, "index.html"), "r", encoding="utf-8") as f:
                    html = f.read()
                api = get_xwebd_api()
                host = getattr(api, "host", "") if api else ""
                html = html.replace("__DEVICE_HOST__", host or "")
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionAbortedError, BrokenPipeError, OSError):
                pass
            except Exception as e:
                logger.error("index.html 发送失败: %s", e)
                self.send_error(500)
        elif path == "/style.css":
            self._send_file(os.path.join(STATIC_DIR, "style.css"), "text/css; charset=utf-8")
        elif path == "/app.js":
            self._send_file(os.path.join(STATIC_DIR, "app.js"), "application/javascript; charset=utf-8")
        elif path.startswith("/clock-previews/"):
            name = path[len("/clock-previews/"):]
            if (not name.endswith(".png") or "/" in name or "\\" in name or ".." in name
                    or not all(c.isalnum() or c in "_-." for c in name)):
                self.send_error(404)
            else:
                fp = os.path.join(STATIC_DIR, "clock_previews", name)
                if os.path.exists(fp):
                    self._send_file(fp, "image/png")
                else:
                    self.send_error(404)
        elif path.startswith("/api/music/file/"):
            self._send_music_file(unquote(path[len("/api/music/file/"):]))
        elif path.startswith("/api/"):
            self._handle_api("GET", path, None, parse_qs(parsed.query))
        else:
            self.send_error(404)

    def _send_music_file(self, name):
        item = music_store.get_song_file(name)
        if not item:
            self.send_error(404)
            return
        try:
            with open(item["path"], "rb") as f:
                data = f.read()
        except Exception:
            self.send_error(404)
            return
        total = len(data)
        start, end = 0, total - 1
        status = 200
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            try:
                sm = rng[len("bytes="):].split(",", 1)[0].strip()
                a, _, b = sm.partition("-")
                if a == "":
                    suffix = int(b)
                    start = max(0, total - suffix)
                else:
                    start = int(a)
                    if b:
                        end = min(total - 1, int(b))
                if start < 0 or start > end or start >= total:
                    raise ValueError("bad range")
                status = 206
            except Exception:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % total)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        body = data[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(body)))
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_POST(self):
        """处理 POST 请求

        路由规则：
        - /api/upload → 文件上传处理（特殊处理 multipart/form-data）
        - /api/* → 转发到 API 处理器
        - 其他 → 返回 404
        """
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/api/upload":
            self._handle_upload()
        elif path.startswith("/api/"):
            content_type = self.headers.get("Content-Type", "")
            if "multipart/form-data" in content_type:
                self._handle_api("POST", path, None, query)
            else:
                data = self._read_body()
                if data is None:
                    self._send_json({"error": "Invalid JSON body"}, 400)
                    return
                self._handle_api("POST", path, data, query)
        else:
            self.send_error(404)

    def do_PUT(self):
        """处理 PUT 请求

        路由规则：
        - /api/* → 转发到 API 处理器
        - 其他 → 返回 404
        """
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path.startswith("/api/"):
            data = self._read_body()
            if data is None:
                self._send_json({"error": "Invalid JSON body"}, 400)
                return
            self._handle_api("PUT", path, data, query)
        else:
            self.send_error(404)

    def do_DELETE(self):
        """处理 DELETE 请求

        路由规则：
        - /api/* → 转发到 API 处理器
        - 其他 → 返回 404
        """
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            self._handle_api("DELETE", path, None, parse_qs(parsed.query))
        else:
            self.send_error(404)

    def _handle_upload(self):
        """处理文件上传请求

        接收前端通过 multipart/form-data 上传的文件，解析出文件数据后，
        通过 HTTP 请求代理转发到设备端 xwebd 的 /api/upload 接口。
        上传进度存储在 _upload_progress 字典中，前端可轮询查询。

        流程：
        1. 接收上传数据（分块读取，记录接收进度 0-50%）
        2. 解析 multipart/form-data，提取文件内容和文件名
        3. 将文件保存到临时目录，然后转发到设备端（进度 55-100%）
        4. 清理临时文件
        """
        xwebd = get_xwebd_api()
        if not xwebd:
            self._send_json({"error": "xwebd not connected"}, 503)
            return
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            self._send_json({"error": "Expected multipart/form-data"}, 400)
            return
        boundary = content_type.split("boundary=")[-1].strip()
        content_length = int(self.headers.get("Content-Length", 0))
        upload_max = 20 * 1024 * 1024
        if content_length > upload_max:
            self._send_json({"error": f"File too large, max {upload_max // (1024*1024)}MB"}, 400)
            return
        upload_id = str(uuid.uuid4())[:8]
        with _upload_progress_lock:
            _upload_progress[upload_id] = {"progress": 0, "status": "error", "error": "No file found"}
        chunk_size = 65536
        received = 0
        chunks = []
        while received < content_length:
            to_read = min(chunk_size, content_length - received)
            chunk = self.rfile.read(to_read)
            if not chunk:
                break
            chunks.append(chunk)
            received += len(chunk)
            pct = int(received / content_length * 50) if content_length > 0 else 50
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": pct, "status": "receiving", "method": "proxy"}
        raw = b"".join(chunks)
        boundary_bytes = b"--" + boundary.encode()
        parts = raw.split(boundary_bytes)
        file_data = None
        filename = ""
        for part in parts:
            if b"filename=" not in part:
                continue
            header_end = part.find(b"\r\n\r\n")
            if header_end < 0:
                continue
            header = part[:header_end].decode("utf-8", errors="replace")
            for seg in header.split(";"):
                seg = seg.strip()
                if seg.startswith("filename="):
                    filename = seg.split("=", 1)[1].strip('" ')
            file_data = part[header_end + 4:]
            if file_data.endswith(b"\r\n"):
                file_data = file_data[:-2]
            break
        logger.info("上传开始: %s (%d bytes), upload_id=%s", filename, content_length, upload_id)
        if not file_data or not filename:
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": 0, "status": "error", "error": "No file found"}
            self._send_json({"error": "No file found in upload"}, 400)
            return
        try:
            import tempfile
            tmp_dir = tempfile.mkdtemp(prefix="xiaozhi_upload_")
            tmp_path = os.path.join(tmp_dir, os.path.basename(filename))
            with open(tmp_path, "wb") as f:
                f.write(file_data)
            logger.debug("上传接收完成: %d bytes", len(file_data))
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": 55, "status": "forwarding", "method": "http"}
            url = f"http://{xwebd.host}:{xwebd.port}/api/upload"
            logger.info("上传转发到设备: %s -> %s", filename, url)
            with open(tmp_path, "rb") as f:
                req_data = f.read()
            req = Request(
                url, data=req_data, method="POST",
                headers={"Content-Type": "application/octet-stream",
                         "X-Filename": os.path.basename(filename)})
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": 75, "status": "forwarding", "method": "http"}
            with urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": 100, "status": "uploaded", "method": "http"}
            logger.info("上传成功: %s (%d bytes)", filename, len(file_data))
            self._send_json({"ok": True, "upload_id": upload_id, "file_size": len(file_data), "method": "http"})
            try:
                os.unlink(tmp_path)
                os.rmdir(tmp_dir)
            except Exception:
                pass
        except Exception as e:
            logger.error("上传失败: %s", e)
            with _upload_progress_lock:
                _upload_progress[upload_id] = {"progress": 0, "status": "error", "error": str(e)}
            try:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                if tmp_dir and os.path.exists(tmp_dir):
                    os.rmdir(tmp_dir)
            except Exception:
                pass
            self._send_json({"error": f"Upload failed: {e}"}, 500)

    def _handle_api(self, method, path, body, query):
        xwebd = get_xwebd_api()
        handler = _API_ROUTES.get((method, path))
        if handler:
            try:
                result = handler(self, xwebd, body, query)
            except Exception as e:
                logger.error("API error: %s %s: %s", method, path, e)
                self._send_json({"error": str(e)}, 500)
                return
            if result is _STREAM_SENTINEL:
                return
            if result is None:
                return
            if isinstance(result, tuple):
                data, status = result
            else:
                data, status = result, 200
            # 代理层设备端错误(dict 含 error+status)透传原状态码, 如 400 越权路径
            if (status == 200 and isinstance(data, dict)
                    and "error" in data and isinstance(data.get("status"), int)):
                status = data["status"]
            self._send_json(data, status)
            return
        if not xwebd and (path.startswith("/api/assistant/") or path.startswith("/api/files/") or path == "/api/upload-progress"):
            self._send_json({"error": "xwebd not connected"}, 503)
            return
        logger.warning("未知API: %s %s", method, path)
        self._send_json({"error": f"Unknown: {method} {path}"}, 404)


def create_server(host="0.0.0.0", port=DEFAULT_PANEL_PORT, device_host=DEFAULT_DEVICE_HOST):
    """创建 HTTP 服务器实例

    始终使用 LIVE 模式，连接真实设备。
    设备离线时 API 请求会返回连接错误。

    Args:
        host: 服务器监听地址，默认 "0.0.0.0"（所有网卡）
        port: 服务器监听端口（默认 3000）
        device_host: 设备 IP 地址（默认从 XIAOZHI_DEVICE_HOST 环境变量读取）

    Returns:
        ThreadingHTTPServer: 已配置好的 HTTP 服务器实例
    """
    xwebd_api = XwebdAPI(device_host, XWEBD_PORT)
    if device_host:
        xwebd_api.check_connection()
    set_apis(xwebd_api)

    logger.info("创建服务器: %s:%d, device=%s", host, port, device_host)
    server = ThreadingHTTPServer((host, port), ControlPanelHandler)
    return server


def start_server(host="0.0.0.0", port=DEFAULT_PANEL_PORT, device_host=DEFAULT_DEVICE_HOST, open_browser=True):
    """启动控制面板 HTTP 服务器

    创建服务器实例，打印启动信息，可选自动打开浏览器，
    然后进入服务循环。

    Args:
        host: 服务器监听地址，默认 "0.0.0.0"
        port: 服务器监听端口（默认 3000）
        device_host: 设备 IP 地址（默认从 XIAOZHI_DEVICE_HOST 环境变量读取）
        open_browser: 是否自动打开浏览器，默认 True
    """
    server = create_server(host, port, device_host)
    url = f"http://localhost:{port}"
    logger.info("服务器启动: %s", url)

    print(f"=== xiaozhi-zhiban 控制面板 v3.0 ===")
    print(f"  面板: {url}")
    print(f"  xwebd: {device_host}:{XWEBD_PORT}")
    print(f"  按 Ctrl+C 停止")
    print()

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务器已停止")
        logger.info("服务器已停止")
        server.shutdown()
