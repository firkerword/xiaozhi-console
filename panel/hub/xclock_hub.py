#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xclock-hub — 智伴 1X 待机时钟 xclock 的轻量控制/监控中心

- 只依赖 Python 标准库（MQTT 桥接需要 paho-mqtt，可选）
- 代理设备 xclock 的 Web API（:8090），供手机/平板/HAOS iframe 使用
- 可选 MQTT Discovery：接入 Home Assistant OS，自动发现实体
"""
import asyncio
import concurrent.futures
import hashlib
import http.client
import ipaddress
import json
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote, unquote

_PANEL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PANEL_DIR not in sys.path:
    sys.path.insert(0, _PANEL_DIR)
import music_store
import miyin_source

import lanchat


def _load_addon_options():
    """Home Assistant Supervisor 会把 add-on 配置写到 /data/options.json"""
    path = os.environ.get("XCLOCK_OPTIONS_PATH", "/data/options.json")
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


OPTS = _load_addon_options()


def _truthy(v, default=True):
    if v is None:
        return default
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


XCLOCK_URL = str(OPTS.get("xclock_url") or os.environ.get("XCLOCK_URL") or "http://192.168.1.143:8090").rstrip("/")
_XCLOCK_DEVICE_HOST = os.environ.get("XCLOCK_DEVICE_HOST", "").strip()
if _XCLOCK_DEVICE_HOST:
    XCLOCK_URL = "http://%s:8090" % _XCLOCK_DEVICE_HOST
AUTO_DISCOVER = _truthy(os.environ.get("AUTO_DISCOVER") if "AUTO_DISCOVER" in os.environ else OPTS.get("auto_discover"), True)
SCAN_SUBNET = str(OPTS.get("scan_subnet") or os.environ.get("SCAN_SUBNET", "")).strip()
HUB_PORT = int(os.environ.get("HUB_PORT", "8091"))
MCP_PORT = int(os.environ.get("MCP_PORT", "8095"))
WX_PORT = int(str(OPTS.get("wxbridge_port") or os.environ.get("WXBRIDGE_PORT") or "8095"))
POLL_SEC = float(OPTS.get("poll_sec") or os.environ.get("POLL_SEC", "3"))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

MQTT_HOST = str(OPTS.get("mqtt_host") or os.environ.get("MQTT_HOST", "")).strip()
MQTT_PORT = int(OPTS.get("mqtt_port") or os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = str(OPTS.get("mqtt_user") or os.environ.get("MQTT_USER", "")).strip()
MQTT_PASS = str(OPTS.get("mqtt_pass") or os.environ.get("MQTT_PASS", "")).strip()

# HA Supervisor API（加载项内）或手工 ha_url + ha_token（独立 Docker）
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "").strip()
HA_URL = str(OPTS.get("ha_url") or os.environ.get("HA_URL", "")).strip().rstrip("/")
HA_TOKEN = str(OPTS.get("ha_token") or os.environ.get("HA_TOKEN", "")).strip()
HA_API_BASE = ""
HA_AUTH = ""
if SUPERVISOR_TOKEN:
    HA_API_BASE = "http://supervisor/core/api"
    HA_AUTH = SUPERVISOR_TOKEN
elif HA_URL and HA_TOKEN:
    HA_API_BASE = HA_URL + "/api"
    HA_AUTH = HA_TOKEN
HA_WEATHER_ENTITY = str(OPTS.get("ha_weather_entity") or os.environ.get("HA_WEATHER_ENTITY", "")).strip()
HA_SENSORS = [x.strip() for x in str(OPTS.get("ha_sensors") or os.environ.get("HA_SENSORS", "")).split(",") if x.strip()]
MQTT_PREFIX = os.environ.get("MQTT_PREFIX", "xclock").strip("/") or "xclock"
HA_DISCOVERY_PREFIX = os.environ.get("HA_DISCOVERY_PREFIX", "homeassistant").strip("/") or "homeassistant"

TOPIC_HUB = MQTT_PREFIX + "/state/hub"
TOPIC_CMD_STYLE = MQTT_PREFIX + "/cmd/style"
TOPIC_CMD_SHOW = MQTT_PREFIX + "/cmd/show"
TOPIC_ST_ONLINE = MQTT_PREFIX + "/state/online"
TOPIC_ST_STYLE = MQTT_PREFIX + "/state/style"
TOPIC_ST_STYLE_NAME = MQTT_PREFIX + "/state/style_name"
TOPIC_ST_PCT = MQTT_PREFIX + "/state/pct"
TOPIC_ST_CHARGING = MQTT_PREFIX + "/state/charging"
TOPIC_ST_WIFI = MQTT_PREFIX + "/state/wifi"
TOPIC_ST_CLOCK_ACTIVE = MQTT_PREFIX + "/state/clock_active"
TOPIC_ST_STATE = MQTT_PREFIX + "/state/state"
TOPIC_ST_ENABLED = MQTT_PREFIX + "/state/enabled"

START_TIME = time.time()
STYLES_TTL = 120.0
PREVIEW_TTL = 86400.0
HISTORY_MAX = 1440
HISTORY_SAMPLE_SEC = 60
HISTORY_DIR = "/data" if os.path.isdir("/data") else os.path.dirname(os.path.abspath(__file__))
HISTORY_PATH = os.path.join(HISTORY_DIR, "xclock_history.json")
HISTORY = []
HISTORY_LOCK = threading.Lock()
_PREVIEW_CACHE = {}
MQTT_LAST_STATE = None
MQTT_LAST_PUB = 0.0

STATE_LOCK = threading.Lock()
STATE = {
    "online": False,
    "device": {},
    "styles": {},
    "styles_ts": 0.0,
    "last_update": 0,
    "error": None,
    "dashboard": {},
    "dashboard_sig": "",
    "dashboard_pushed": 0.0,
    "metrics": {
        "polls": 0,
        "errors": 0,
        "last_latency_ms": -1,
        "styles_refresh": 0,
        "preview_hits": 0,
        "preview_misses": 0,
        "device_posts": 0,
    },
}
MQTT_STATUS = {"enabled": False, "connected": False, "error": None}
MQTT_CLIENT = None
MQTT_DISCOVERY_SENT_FOR = ""


def _load_history():
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            obj = json.load(f)
        samples = obj.get("samples") if isinstance(obj, dict) else []
        if isinstance(samples, list):
            cleaned = []
            for s in samples:
                if isinstance(s, dict) and isinstance(s.get("t"), (int, float)):
                    cleaned.append({
                        "t": int(s["t"]),
                        "pct": s.get("pct"),
                        "charging": 1 if s.get("charging") else 0,
                        "wifi": 1 if s.get("wifi") else 0,
                        "state": str(s.get("state") or ""),
                        "style": str(s.get("style") or ""),
                    })
            cleaned.sort(key=lambda x: x["t"])
            HISTORY[:] = cleaned[-HISTORY_MAX:]
    except Exception:
        pass


def _save_history():
    try:
        os.makedirs(os.path.dirname(HISTORY_PATH) or ".", exist_ok=True)
        tmp = HISTORY_PATH + ".tmp"
        with HISTORY_LOCK:
            data = {"updated": int(time.time()), "samples": list(HISTORY)}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, HISTORY_PATH)
    except Exception:
        pass


def record_history(status, now):
    with HISTORY_LOCK:
        last_t = HISTORY[-1]["t"] if HISTORY else 0
        if now - last_t < HISTORY_SAMPLE_SEC:
            return
        HISTORY.append({
            "t": int(now),
            "pct": status.get("pct"),
            "charging": 1 if status.get("charging") else 0,
            "wifi": 1 if status.get("wifi") else 0,
            "state": str(status.get("state") or ""),
            "style": str(status.get("style") or ""),
        })
        if len(HISTORY) > HISTORY_MAX:
            del HISTORY[:len(HISTORY) - HISTORY_MAX]
    _save_history()


_load_history()


def log(msg):
    print(time.strftime("[%Y-%m-%d %H:%M:%S]"), msg, flush=True)


def device_call(method, path, payload=None, timeout=4.0, raw=False):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(XCLOCK_URL + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            ctype = resp.headers.get("Content-Type", "application/octet-stream")
            if raw:
                return resp.status, ctype, body
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise RuntimeError("HTTP %s %s %s" % (e.code, path, detail))
    except Exception as e:
        raise RuntimeError(str(e))


def wx_base_url():
    """设备端微聊桥 wxbridge（默认 :8095）地址，跟随 xclock 设备主机。"""
    host = urlparse(XCLOCK_URL).hostname or ""
    return ("http://%s:%d" % (host, WX_PORT)) if host else ""


def wx_proxy(method, path, data=None, ctype=None, timeout=8.0):
    """把请求转发到设备端 wxbridge，返回 (status, content_type, body)。"""
    base = wx_base_url()
    if not base:
        return 502, "application/json; charset=utf-8", json.dumps(
            {"ok": False, "error": "device host unknown"}).encode("utf-8")
    headers = {}
    if ctype:
        headers["Content-Type"] = ctype
    if data is not None:
        headers["Content-Length"] = str(len(data))
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (resp.status,
                    resp.headers.get("Content-Type", "application/json; charset=utf-8"),
                    resp.read())
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        ctype = None
        try:
            ctype = e.headers.get("Content-Type")
        except Exception:
            pass
        return (e.code, ctype or "application/json; charset=utf-8", body)
    except Exception as e:
        return (502, "application/json; charset=utf-8",
                json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode("utf-8"))


def amr_to_wav(data):
    """Decode AMR-NB bytes to PCM WAV (browser-playable) via ffmpeg."""
    if not data:
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            inp = os.path.join(td, "in.amr")
            outp = os.path.join(td, "out.wav")
            with open(inp, "wb") as f:
                f.write(data)
            r = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "amr", "-i", inp,
                 "-ar", "16000", "-ac", "1", outp],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if r.returncode != 0:
                return None
            with open(outp, "rb") as f:
                out = f.read()
    except Exception:
        return None
    if len(out) < 44 or not out.startswith(b"RIFF") or out[8:12] != b"WAVE":
        return None
    return out


def ha_api_get(path, timeout=5.0):
    if not HA_API_BASE or not HA_AUTH:
        return None
    try:
        req = urllib.request.Request(HA_API_BASE + path,
                                     headers={"Authorization": "Bearer " + HA_AUTH,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def ha_api_post(path, payload, timeout=5.0):
    if not HA_API_BASE or not HA_AUTH:
        return None, "HA API not configured"
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(HA_API_BASE + path, data=data, method="POST",
                                     headers={"Authorization": "Bearer " + HA_AUTH,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return (json.loads(body) if body.strip() else {}), None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return None, "HTTP %s %s" % (e.code, detail)
    except Exception as e:
        return None, str(e)


WEATHER_MAP = {
    "sunny": ("sun", "晴"),
    "clear-night": ("moon", "晴"),
    "partlycloudy": ("partly", "多云"),
    "cloudy": ("cloud", "阴"),
    "rainy": ("rain", "小雨"),
    "pouring": ("rain", "大雨"),
    "lightning": ("storm", "雷雨"),
    "lightning-rainy": ("storm", "雷雨"),
    "snowy": ("snow", "雪"),
    "snowy-rainy": ("snow", "雨雪"),
    "fog": ("fog", "雾"),
    "windy": ("wind", "大风"),
    "windy-variant": ("wind", "大风"),
    "hail": ("storm", "暴雨"),
    "exceptional": ("cloud", "特殊"),
}


def _is_number(v):
    try:
        float(str(v))
        return True
    except Exception:
        return False


def _fmt_num(v):
    try:
        f = float(v)
    except Exception:
        return None
    if abs(f - round(f)) < 0.05:
        return str(int(round(f)))
    return ("%.1f" % f).rstrip("0").rstrip(".")


def _sensor_label(entity_id, attrs):
    text = (str(attrs.get("friendly_name", "")) + " " + entity_id).lower()
    if "pm2.5" in text or "pm25" in text or "pm_2_5" in text:
        return "PM2.5"
    if "co2" in text or "二氧化碳" in text:
        return "CO2"
    if "温度" in text or "temp" in text:
        return "温度"
    if "湿度" in text or "humid" in text:
        return "湿度"
    if "空气" in text or "aqi" in text:
        return "空气"
    if "光照" in text or "illumin" in text or "lux" in text:
        return "光照"
    if "噪声" in text or "noise" in text:
        return "噪声"
    return "数据"


def _sensor_value(state_obj):
    state = str(state_obj.get("state", "")).strip()
    attrs = state_obj.get("attributes", {}) or {}
    if state in ("", "unknown", "unavailable"):
        return "--"
    if state in ("on", "off"):
        return "开" if state == "on" else "关"
    if _is_number(state):
        unit = str(attrs.get("unit_of_measurement", "")).strip()
        f = float(state)
        if unit in ("°C", "C"):
            unit = "℃"
        elif unit in ("°F", "F"):
            f = (f - 32.0) * 5.0 / 9.0
            unit = "℃"
        elif unit == "%":
            unit = "%"
        else:
            unit = ""
        s = _fmt_num(f)
        return (s + unit) if s is not None else "--"
    return state[:6]


def build_dashboard_payload():
    if not HA_API_BASE or not HA_AUTH:
        return None
    states = ha_api_get("/states", timeout=6.0)
    if not isinstance(states, list):
        return None
    by_id = {}
    for s in states:
        if isinstance(s, dict) and s.get("entity_id"):
            by_id[str(s.get("entity_id"))] = s

    payload = {"w_icon": "cloud", "w_cond": "", "w_temp": "", "w_hum": ""}
    w = None
    if HA_WEATHER_ENTITY:
        w = by_id.get(HA_WEATHER_ENTITY)
    if not w:
        for s in states:
            if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("weather."):
                w = s
                break
    if w:
        st = str(w.get("state", "")).lower()
        attrs = w.get("attributes", {}) or {}
        icon, cond = WEATHER_MAP.get(st, ("cloud", "特殊"))
        payload["w_icon"] = icon
        payload["w_cond"] = cond
        try:
            t = float(attrs.get("temperature"))
            tu = str(attrs.get("temperature_unit", "°C"))
            if tu in ("°F", "F"):
                t = (t - 32.0) * 5.0 / 9.0
            payload["w_temp"] = "%d℃" % int(round(t))
        except Exception:
            payload["w_temp"] = "--"
        try:
            payload["w_hum"] = "%d%%" % int(round(float(attrs.get("humidity"))))
        except Exception:
            pass

    sensor_ids = list(HA_SENSORS[:3])
    if not sensor_ids:
        chosen = []
        seen = set()
        for priority in ("温度", "湿度", "PM2.5", "CO2", "空气", "光照", "噪声"):
            for s in states:
                if not isinstance(s, dict):
                    continue
                eid = str(s.get("entity_id", ""))
                if not eid.startswith("sensor.") or eid in chosen:
                    continue
                state = str(s.get("state", "")).strip()
                attrs = s.get("attributes", {}) or {}
                unit = str(attrs.get("unit_of_measurement", ""))
                if not _is_number(state) or unit not in ("°C", "°F", "%", "ppm", "μg/m³", "lx", "Lux"):
                    continue
                if _sensor_label(eid, attrs) == priority:
                    chosen.append(eid)
                    break
            if len(chosen) >= 3:
                break
        sensor_ids = chosen

    for idx, sid in enumerate(sensor_ids[:3]):
        s = by_id.get(sid)
        if not s:
            continue
        attrs = s.get("attributes", {}) or {}
        payload["i%d_label" % (idx + 1)] = _sensor_label(sid, attrs)
        payload["i%d_value" % (idx + 1)] = _sensor_value(s)

    STATE["dashboard"] = payload
    return payload


def refresh_dashboard(force=False):
    if not HA_API_BASE or not HA_AUTH:
        return False
    payload = build_dashboard_payload()
    if not payload:
        return False
    sig = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    now = time.time()
    with STATE_LOCK:
        if not force and sig == STATE.get("dashboard_sig") and now - STATE.get("dashboard_pushed", 0) < 300:
            return True
    try:
        device_call("POST", "/api/dashboard", payload, timeout=4.0)
        with STATE_LOCK:
            STATE["dashboard_sig"] = sig
            STATE["dashboard_pushed"] = now
            STATE["metrics"]["device_posts"] = STATE["metrics"].get("device_posts", 0) + 1
        return True
    except Exception:
        return False


def probe_xclock(ip, port=8090, timeout=1.5):
    """检查指定 IP 是否为 xclock 设备（/api/status 特征）"""
    if not ip:
        return None
    try:
        url = "http://%s:%d/api/status" % (ip, port)
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("ok") and "style" in data and "clock_sec" in data:
            return data
    except Exception:
        return None
    return None


def resolve_scan_subnet(subnet=None):
    s = str(subnet or SCAN_SUBNET or "").strip()
    if not s:
        try:
            host = urlparse(XCLOCK_URL).hostname or ""
            parts = host.split(".")
            if len(parts) == 4 and all(p.isdigit() for p in parts):
                s = ".".join(parts[:3]) + ".0/24"
        except Exception:
            pass
    if not s:
        s = "192.168.1.0/24"
    if "/" not in s:
        s += "/24"
    return s


def scan_xclock_subnet(subnet=None, port=8090, timeout=0.35, workers=64):
    """并发扫描局域网 /24 网段内开放的 xclock 设备"""
    net_str = resolve_scan_subnet(subnet)
    try:
        net = ipaddress.ip_network(net_str, strict=False)
    except Exception:
        net = ipaddress.ip_network("192.168.1.0/24")
    hosts = [str(ip) for ip in net.hosts()]
    if len(hosts) > 1024:
        hosts = hosts[:1024]

    def check(ip):
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                pass
        except Exception:
            return None
        info = probe_xclock(ip, port, timeout=1.5)
        if not info:
            return None
        return {
            "ip": ip,
            "style": info.get("style"),
            "style_name": info.get("style_name"),
            "pct": info.get("pct"),
            "state": info.get("state"),
        }

    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(check, hosts):
            if r:
                found.append(r)
    found.sort(key=lambda x: tuple(int(p) for p in x["ip"].split(".")) if all(p.isdigit() for p in x["ip"].split(".")) else (0,))
    return found


def apply_device_host(host):
    """切换设备 IP，并通知同容器内的 Panel 后端重连"""
    global XCLOCK_URL
    new_url = "http://%s:8090" % host
    old = XCLOCK_URL
    XCLOCK_URL = new_url
    if old != new_url:
        log("device host -> %s" % host)
    try:
        body = json.dumps({"host": host}).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", 3000, timeout=5)
        conn.request("POST", "/api/connect", body=body,
                     headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        resp = conn.getresponse()
        resp.read()
        conn.close()
    except Exception:
        pass


def auto_discover_if_needed(force=False):
    """启动/离线自动发现：先试当前地址，不通再扫描网段"""
    if not AUTO_DISCOVER and not force:
        return []
    u = urlparse(XCLOCK_URL)
    host = u.hostname
    port = u.port or 8090
    if host and not force and probe_xclock(host, port, timeout=1.5):
        return []
    log("scanning LAN for xclock device (%s)..." % resolve_scan_subnet())
    found = scan_xclock_subnet()
    if found:
        apply_device_host(found[0]["ip"])
        log("discovered xclock device: %s" % ", ".join(x["ip"] for x in found))
    else:
        log("no xclock device found in %s" % resolve_scan_subnet())
    return found


def poll_once(fetch_styles=True, force_styles=False):
    global MQTT_DISCOVERY_SENT_FOR
    t0 = time.time()
    now = time.time()
    with STATE_LOCK:
        STATE["metrics"]["polls"] = STATE["metrics"].get("polls", 0) + 1
        need_styles = bool(fetch_styles) and (
            force_styles or not STATE.get("styles") or
            now - STATE.get("styles_ts", 0) >= STYLES_TTL)
    try:
        status = device_call("GET", "/api/status", timeout=3.0)
        latency_ms = int((time.time() - t0) * 1000)
    except Exception as e:
        with STATE_LOCK:
            STATE["online"] = False
            STATE["error"] = str(e)
            STATE["last_update"] = time.time()
            STATE["metrics"]["errors"] = STATE["metrics"].get("errors", 0) + 1
            STATE["metrics"]["last_latency_ms"] = int((time.time() - t0) * 1000)
        return
    styles = None
    if need_styles:
        try:
            styles = device_call("GET", "/api/styles", timeout=3.0)
            with STATE_LOCK:
                STATE["metrics"]["styles_refresh"] = STATE["metrics"].get("styles_refresh", 0) + 1
        except Exception:
            styles = None
    now = time.time()
    with STATE_LOCK:
        STATE["online"] = True
        STATE["device"] = status
        if styles:
            STATE["styles"] = styles
            STATE["styles_ts"] = now
        STATE["last_update"] = now
        STATE["error"] = None
        STATE["metrics"]["last_latency_ms"] = latency_ms
    record_history(status, now)
    if styles and MQTT_STATUS.get("connected"):
        ids = ",".join([s.get("id", "") for s in styles.get("styles", [])])
        if ids != MQTT_DISCOVERY_SENT_FOR:
            publish_mqtt_discovery()


def snapshot():
    now = time.time()
    with STATE_LOCK:
        data = {
            "ok": True,
            "online": STATE["online"],
            "device": dict(STATE["device"]),
            "styles": dict(STATE["styles"]),
            "last_update": STATE["last_update"],
            "error": STATE["error"],
            "metrics": dict(STATE.get("metrics", {})),
            "styles_ts": STATE.get("styles_ts", 0),
            "dashboard_pushed": STATE.get("dashboard_pushed", 0),
        }
    with HISTORY_LOCK:
        hist_count = len(HISTORY)
    lc_stats = {}
    try:
        lc_stats = lanchat.stats()
    except Exception:
        lc_stats = {}
    data["server"] = {
        "uptime_s": int(now - START_TIME),
        "poll_sec": POLL_SEC,
        "mcp_port": MCP_PORT,
        "wxbridge_port": WX_PORT,
        "mcp_tools": len(MCP_TOOLS),
        "lanchat": lc_stats,
        "history_samples": hist_count,
        "history_max": HISTORY_MAX,
        "history_sample_sec": HISTORY_SAMPLE_SEC,
        "preview_cache": len(_PREVIEW_CACHE),
        "preview_ttl": int(PREVIEW_TTL),
        "styles_ttl": int(STYLES_TTL),
    }
    data["mqtt"] = dict(MQTT_STATUS)
    data["xclock_url"] = XCLOCK_URL
    data["wx_url"] = wx_base_url()
    data["device_host"] = urlparse(XCLOCK_URL).hostname or ""
    data["auto_discover"] = AUTO_DISCOVER
    data["scan_subnet"] = resolve_scan_subnet()
    data["ha_bridge"] = bool(HA_API_BASE and HA_AUTH)
    data["dashboard"] = dict(STATE.get("dashboard", {}))
    return data


# ---------------- MQTT / Home Assistant Discovery ----------------
DEVICE_INFO = {
    "identifiers": ["xclock_gs705b"],
    "name": "智伴1X 待机时钟",
    "manufacturer": "xclock",
    "model": "GS705B 待机时钟屏保",
    "sw_version": "xclock-hub",
}


def ha_entity_common():
    return {
        "availability_topic": TOPIC_ST_ONLINE,
        "payload_available": "ON",
        "payload_not_available": "OFF",
        "device": DEVICE_INFO,
    }


def publish_mqtt_discovery():
    global MQTT_DISCOVERY_SENT_FOR
    client = MQTT_CLIENT
    if not client or not MQTT_STATUS.get("connected"):
        return
    with STATE_LOCK:
        styles = dict(STATE["styles"])
    style_ids = [s.get("id") for s in styles.get("styles", []) if s.get("id")]
    if not style_ids:
        style_ids = ["forest", "aurora", "gradient", "neon", "pixel", "eink", "flip", "smart", "led", "aquarium"]
    MQTT_DISCOVERY_SENT_FOR = ",".join(style_ids)

    def pub(topic, obj):
        client.publish(topic, json.dumps(obj, ensure_ascii=False), retain=True)

    d = HA_DISCOVERY_PREFIX
    c = ha_entity_common()

    select_style = dict(c)
    select_style.update({
        "name": "时钟风格",
        "unique_id": "xclock_style",
        "command_topic": TOPIC_CMD_STYLE,
        "state_topic": TOPIC_ST_STYLE,
        "options": style_ids,
        "icon": "mdi:palette",
    })
    pub(d + "/select/xclock_style/config", select_style)

    button_show = dict(c)
    button_show.update({
        "name": "立即显示时钟",
        "unique_id": "xclock_show_now",
        "command_topic": TOPIC_CMD_SHOW,
        "payload_press": "PRESS",
        "icon": "mdi:clock-play",
    })
    pub(d + "/button/xclock_show_now/config", button_show)

    sensor_pct = dict(c)
    sensor_pct.update({
        "name": "电量",
        "unique_id": "xclock_battery_pct",
        "state_topic": TOPIC_ST_PCT,
        "unit_of_measurement": "%",
        "device_class": "battery",
        "state_class": "measurement",
    })
    pub(d + "/sensor/xclock_battery_pct/config", sensor_pct)

    sensor_name = dict(c)
    sensor_name.update({
        "name": "当前风格",
        "unique_id": "xclock_style_name",
        "state_topic": TOPIC_ST_STYLE_NAME,
        "icon": "mdi:image-frame",
    })
    pub(d + "/sensor/xclock_style_name/config", sensor_name)

    sensor_state = dict(c)
    sensor_state.update({
        "name": "设备状态",
        "unique_id": "xclock_device_state",
        "state_topic": TOPIC_ST_STATE,
        "icon": "mdi:information-outline",
    })
    pub(d + "/sensor/xclock_device_state/config", sensor_state)

    for eid, name, topic, dclass, icon in [
        ("xclock_online", "设备在线", TOPIC_ST_ONLINE, "connectivity", "mdi:lan-connect"),
        ("xclock_charging", "充电中", TOPIC_ST_CHARGING, "battery_charging", "mdi:battery-charging"),
        ("xclock_wifi", "WiFi 连接", TOPIC_ST_WIFI, "connectivity", "mdi:wifi"),
        ("xclock_clock_active", "时钟显示中", TOPIC_ST_CLOCK_ACTIVE, None, "mdi:clock-digital"),
    ]:
        cfg = dict(c)
        cfg.update({
            "name": name,
            "unique_id": eid,
            "state_topic": topic,
            "payload_on": "ON",
            "payload_off": "OFF",
            "icon": icon,
        })
        if dclass:
            cfg["device_class"] = dclass
        pub(d + "/binary_sensor/%s/config" % eid, cfg)

    log("MQTT discovery published (%d styles)" % len(style_ids))


def on_mqtt_connect(client, userdata, flags, rc, properties=None):
    code = getattr(rc, "value", rc)
    failed = bool(getattr(rc, "is_failure", False))
    if not failed and isinstance(code, int) and code != 0:
        failed = True
    if failed:
        MQTT_STATUS["connected"] = False
        label = str(rc) if rc is not None else str(code)
        if label in ("", "0") and isinstance(code, int):
            label = str(code)
        auth_failed = ("not authorized" in label.lower()) or ("bad user" in label.lower()) or (code in (4, 5, 134, 135))
        if auth_failed:
            msg = "MQTT 账号或密码错误（%s）" % label
            if not MQTT_USER or not MQTT_PASS:
                msg = "未填写 MQTT 账号/密码，请在加载项配置中填写 mqtt_user 和 mqtt_pass"
        else:
            msg = "MQTT 连接被拒绝：%s" % label
        MQTT_STATUS["error"] = msg
        log("MQTT connect failed: %s (user_set=%s pass_set=%s)" %
            (label, bool(MQTT_USER), bool(MQTT_PASS)))
        return
    MQTT_STATUS["connected"] = True
    MQTT_STATUS["error"] = None
    global MQTT_LAST_STATE
    MQTT_LAST_STATE = None
    log("MQTT connected")
    client.publish(TOPIC_HUB, "online", retain=True)
    client.subscribe(TOPIC_CMD_STYLE)
    client.subscribe(TOPIC_CMD_SHOW)
    publish_mqtt_discovery()
    publish_mqtt_state()


def on_mqtt_disconnect(client, userdata, *args):
    MQTT_STATUS["connected"] = False
    reason = args[1] if len(args) >= 2 else (args[0] if args else None)
    code = getattr(reason, "value", reason)
    if isinstance(code, int) and code != 0:
        if not MQTT_STATUS.get("error"):
            MQTT_STATUS["error"] = "MQTT disconnected: %s" % (str(reason) if reason is not None else code)
    log("MQTT disconnected: %s" % (str(reason) if reason is not None else "unknown"))


def on_mqtt_message(client, userdata, msg):
    topic = msg.topic
    payload = msg.payload.decode("utf-8", "replace").strip()
    if topic == TOPIC_CMD_STYLE and payload:
        threading.Thread(target=mqtt_handle_style, args=(payload,), daemon=True).start()
    elif topic == TOPIC_CMD_SHOW:
        threading.Thread(target=mqtt_handle_show, daemon=True).start()


def mqtt_handle_style(style_id):
    try:
        device_call("POST", "/api/style", {"style": style_id}, timeout=5.0)
        log("MQTT style -> %s" % style_id)
        poll_once(fetch_styles=True, force_styles=True)
        publish_mqtt_state()
    except Exception as e:
        log("MQTT style failed: %s" % e)
        MQTT_STATUS["error"] = str(e)


def mqtt_handle_show():
    try:
        device_call("POST", "/api/show", {}, timeout=5.0)
        log("MQTT show request")
        poll_once(fetch_styles=False)
        publish_mqtt_state()
    except Exception as e:
        log("MQTT show failed: %s" % e)
        MQTT_STATUS["error"] = str(e)


def publish_mqtt_state():
    global MQTT_LAST_STATE, MQTT_LAST_PUB
    client = MQTT_CLIENT
    if not client or not MQTT_STATUS.get("connected"):
        return
    with STATE_LOCK:
        online = STATE["online"]
        dev = dict(STATE["device"])
    on_off = lambda v: "ON" if v else "OFF"
    vals = (online, str(dev.get("style", "")), str(dev.get("style_name", "")),
            str(dev.get("pct", 0) if online else 0), on_off(dev.get("charging", 0)),
            on_off(dev.get("wifi", 0)), on_off(dev.get("clock_active", 0)),
            str(dev.get("state", "offline")) if online else "offline",
            on_off(dev.get("enabled", 0)))
    now = time.time()
    if vals == MQTT_LAST_STATE and now - MQTT_LAST_PUB < 300:
        return
    try:
        client.publish(TOPIC_ST_ONLINE, on_off(online), retain=True)
        client.publish(TOPIC_ST_STYLE, vals[1], retain=True)
        client.publish(TOPIC_ST_STYLE_NAME, vals[2], retain=True)
        client.publish(TOPIC_ST_PCT, vals[3], retain=True)
        client.publish(TOPIC_ST_CHARGING, vals[4], retain=True)
        client.publish(TOPIC_ST_WIFI, vals[5], retain=True)
        client.publish(TOPIC_ST_CLOCK_ACTIVE, vals[6], retain=True)
        client.publish(TOPIC_ST_STATE, vals[7], retain=True)
        client.publish(TOPIC_ST_ENABLED, vals[8], retain=True)
        MQTT_LAST_STATE = vals
        MQTT_LAST_PUB = now
    except Exception as e:
        MQTT_STATUS["error"] = str(e)


def start_mqtt():
    global MQTT_CLIENT
    if not MQTT_HOST:
        return
    try:
        import paho.mqtt.client as mqtt
    except Exception as e:
        MQTT_STATUS["enabled"] = True
        MQTT_STATUS["error"] = "paho-mqtt not installed: %s" % e
        log(MQTT_STATUS["error"])
        return
    MQTT_STATUS["enabled"] = True
    try:
        MQTT_CLIENT = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="xclock-hub-%d" % int(time.time()))
    except Exception:
        MQTT_CLIENT = mqtt.Client(client_id="xclock-hub-%d" % int(time.time()))
    if MQTT_USER:
        MQTT_CLIENT.username_pw_set(MQTT_USER, MQTT_PASS)
    MQTT_CLIENT.will_set(TOPIC_HUB, "offline", retain=True)
    MQTT_CLIENT.on_connect = on_mqtt_connect
    MQTT_CLIENT.on_disconnect = on_mqtt_disconnect
    MQTT_CLIENT.on_message = on_mqtt_message
    try:
        MQTT_CLIENT.connect_async(MQTT_HOST, MQTT_PORT, 30)
        MQTT_CLIENT.loop_start()
        log("MQTT bridge starting -> %s:%s (user_set=%s pass_set=%s)" %
            (MQTT_HOST, MQTT_PORT, bool(MQTT_USER), bool(MQTT_PASS)))
        if not MQTT_USER or not MQTT_PASS:
            log("MQTT warning: mqtt_user / mqtt_pass 未填写，请在加载项配置页填写后重启")
    except Exception as e:
        MQTT_STATUS["error"] = str(e)
        log("MQTT init failed: %s" % e)


def poll_loop():
    last_scan = time.time()
    last_dash = 0.0
    while True:
        poll_once(fetch_styles=True)
        publish_mqtt_state()
        if HA_API_BASE and HA_AUTH and time.time() - last_dash >= 60:
            last_dash = time.time()
            refresh_dashboard()
        if AUTO_DISCOVER and not STATE.get("online") and time.time() - last_scan >= 30:
            last_scan = time.time()
            if auto_discover_if_needed(force=False):
                poll_once(fetch_styles=True, force_styles=True)
                publish_mqtt_state()
                refresh_dashboard()
        time.sleep(POLL_SEC)


# Legacy family chat removed; local WeChat is proxied via /api/wechat/*

PANEL_BACKEND = os.environ.get("PANEL_BACKEND", "127.0.0.1:3000")


class HubHandler(BaseHTTPRequestHandler):
    server_version = "xclock-hub/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _proxy_panel(self, method):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/panel/"):
            self._json(404, {"ok": False, "error": "not found"})
            return
        target = parsed.path[len("/panel"):]
        if parsed.query:
            target += "?" + parsed.query
        length = 0
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except Exception:
            length = 0
        body = self.rfile.read(length) if length > 0 else None
        headers = {}
        for h in ("Content-Type", "Accept", "Range"):
            v = self.headers.get(h)
            if v:
                headers[h] = v
        if body is not None:
            headers["Content-Length"] = str(len(body))
        host, _, port = PANEL_BACKEND.partition(":")
        conn = http.client.HTTPConnection(host or "127.0.0.1", int(port or 3000), timeout=300)
        try:
            conn.request(method, target, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            ctype = resp.getheader("Content-Type")
            if ctype:
                self.send_header("Content-Type", ctype)
            cc = resp.getheader("Cache-Control")
            if cc:
                self.send_header("Cache-Control", cc)
            for extra_h in ("Accept-Ranges", "Content-Range"):
                ev = resp.getheader(extra_h)
                if ev:
                    self.send_header(extra_h, ev)
            clen = resp.getheader("Content-Length")
            if clen is not None:
                self.send_header("Content-Length", clen)
                self.end_headers()
                while True:
                    chunk = resp.read(8192)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                self.wfile.flush()
            else:
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    while True:
                        chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(1)
                        if not chunk:
                            break
                        self.wfile.write(("%x\r\n" % len(chunk)).encode("ascii") + chunk + b"\r\n")
                        self.wfile.flush()
                except Exception:
                    pass
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except Exception:
                    pass
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _proxy_wechat(self, method, parsed):
        """代理设备端 wxbridge（原版微聊本地后端）的 HTTP API。"""
        path = parsed.path
        target = None
        if method == "GET" and path == "/api/wechat/status":
            target = "/api/status"
        elif method == "GET" and path == "/api/wechat/messages":
            target = "/api/messages"
        elif method == "GET" and path.startswith("/api/wechat/voice/"):
            rel = path[len("/api/wechat/voice/"):]
            name = unquote(rel)
            if not name or "/" in name or "\\" in name or ".." in name:
                self._json(400, {"ok": False, "error": "bad voice name"})
                return
            status, rtype, data = wx_proxy("GET", "/files/voice/" + rel)
            if status != 200:
                self._send(status, rtype, data)
                return
            wav = amr_to_wav(data)
            if not wav:
                self._json(502, {"ok": False, "error": "AMR convert failed (ffmpeg missing?)"})
                return
            self._send(200, "audio/wav", wav, {"Content-Disposition": "inline"})
            return
        elif method == "GET" and path.startswith("/api/wechat/files/"):
            target = "/files/" + path[len("/api/wechat/files/"):]
        elif method == "POST" and path in (
                "/api/wechat/send_text", "/api/wechat/send_voice",
                "/api/wechat/delete", "/api/wechat/clear"):
            target = "/api/" + path.rsplit("/", 1)[-1]
        if not target:
            self._json(404, {"ok": False, "error": "wechat api not found"})
            return
        if parsed.query:
            target += "?" + parsed.query
        length = 0
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except Exception:
            length = 0
        if length > 1024 * 1024:
            self._json(413, {"ok": False, "error": "payload too large"})
            return
        body = self.rfile.read(length) if (method == "POST" and length > 0) else None
        if method == "POST" and body is None:
            body = b""
        ctype = self.headers.get("Content-Type") if body else None
        status, rtype, data = wx_proxy(method, target, data=body, ctype=ctype)
        self._send(status, rtype, data)

    def _send(self, code, ctype, body, extra_headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if not (extra_headers and any(k.lower() == "cache-control" for k in extra_headers)):
            self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, code, obj):
        self._send(code, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False))

    def do_OPTIONS(self):
        self._send(204, "text/plain", b"")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/panel":
            self.send_response(302)
            self.send_header("Location", "panel/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.startswith("/panel/"):
            self._proxy_panel("GET")
            return
        if path.startswith("/api/wechat/"):
            self._proxy_wechat("GET", parsed)
            return
        if path in ("/style.css", "/app.js", "/device.js"):
            name = path[1:]
            try:
                with open(os.path.join(STATIC_DIR, name), "rb") as f:
                    body = f.read()
                ctype = ("text/css; charset=utf-8" if name.endswith(".css")
                         else "application/javascript; charset=utf-8")
                self._send(200, ctype, body)
            except Exception as e:
                self._send(404, "text/plain; charset=utf-8", "asset missing: %s" % e)
            return
        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(STATIC_DIR, "index.html"), "rb") as f:
                    body = f.read()
                self._send(200, "text/html; charset=utf-8", body)
            except Exception as e:
                self._send(500, "text/plain; charset=utf-8", "dashboard missing: %s" % e)
            return
        if path == "/api/hub":
            self._json(200, snapshot())
            return
        if path == "/api/scan":
            found = scan_xclock_subnet()
            if found:
                apply_device_host(found[0]["ip"])
                poll_once(fetch_styles=True, force_styles=True)
                publish_mqtt_state()
            self._json(200, {"ok": True, "devices": found, "xclock_url": XCLOCK_URL,
                             "device_host": urlparse(XCLOCK_URL).hostname or ""})
            return
        if path == "/api/status":
            try:
                data = device_call("GET", "/api/status", timeout=3.0)
                self._json(200, data)
            except Exception as e:
                self._json(502, {"ok": False, "online": False, "error": str(e)})
            return
        if path == "/api/styles":
            with STATE_LOCK:
                cached = dict(STATE["styles"])
                age = time.time() - STATE.get("styles_ts", 0)
            if cached and age < STYLES_TTL:
                self._json(200, cached)
                return
            try:
                data = device_call("GET", "/api/styles", timeout=3.0)
                with STATE_LOCK:
                    STATE["styles"] = data
                    STATE["styles_ts"] = time.time()
                    STATE["metrics"]["styles_refresh"] = STATE["metrics"].get("styles_refresh", 0) + 1
                self._json(200, data)
            except Exception as e:
                if cached:
                    self._json(200, cached)
                else:
                    self._json(502, {"ok": False, "error": str(e)})
            return
        if path == "/api/history":
            qs = parse_qs(parsed.query)
            try:
                hours = float((qs.get("hours") or ["24"])[0])
            except Exception:
                hours = 24.0
            hours = max(0.1, min(hours, 48.0))
            cutoff = time.time() - hours * 3600.0
            with HISTORY_LOCK:
                samples = [dict(x) for x in HISTORY if x.get("t", 0) >= cutoff]
            self._json(200, {
                "ok": True,
                "samples": samples,
                "sample_sec": HISTORY_SAMPLE_SEC,
                "max": HISTORY_MAX,
                "hours": hours,
            })
            return
        if path.startswith("/previews/"):
            name = path[len("/previews/"):]
            if not name or "/" in name or "\\" in name or ".." in name:
                self._json(400, {"ok": False, "error": "bad name"})
                return
            now = time.time()
            entry = _PREVIEW_CACHE.get(name)
            if entry and now - entry[0] < PREVIEW_TTL:
                with STATE_LOCK:
                    STATE["metrics"]["preview_hits"] = STATE["metrics"].get("preview_hits", 0) + 1
                self._send(200, entry[1], entry[2], {"Cache-Control": "public, max-age=3600"})
                return
            with STATE_LOCK:
                STATE["metrics"]["preview_misses"] = STATE["metrics"].get("preview_misses", 0) + 1
            try:
                _, ctype, body = device_call("GET", "/previews/" + name, timeout=4.0, raw=True)
                _PREVIEW_CACHE[name] = (now, ctype, body)
                self._send(200, ctype, body, {"Cache-Control": "public, max-age=3600"})
            except Exception as e:
                if entry:
                    with STATE_LOCK:
                        STATE["metrics"]["preview_hits"] = STATE["metrics"].get("preview_hits", 0) + 1
                    self._send(200, entry[1], entry[2], {"Cache-Control": "public, max-age=300"})
                else:
                    self._json(502, {"ok": False, "error": str(e)})
            return
        if path == "/favicon.ico":
            self._send(204, "image/x-icon", b"")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_PUT(self):
        if urlparse(self.path).path.startswith("/panel/"):
            self._proxy_panel("PUT")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_DELETE(self):
        if urlparse(self.path).path.startswith("/panel/"):
            self._proxy_panel("DELETE")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_PATCH(self):
        if urlparse(self.path).path.startswith("/panel/"):
            self._proxy_panel("PATCH")
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/panel/"):
            self._proxy_panel("POST")
            return
        if path.startswith("/api/wechat/"):
            self._proxy_wechat("POST", parsed)
            return
        length = 0
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except Exception:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        body = {}
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = {}
        if path == "/api/style":
            style = (body.get("style") or "").strip()
            if not style:
                self._json(400, {"ok": False, "error": "style required"})
                return
            try:
                r = device_call("POST", "/api/style", {"style": style}, timeout=6.0)
                poll_once(fetch_styles=True, force_styles=True)
                publish_mqtt_state()
                self._json(200, r)
            except Exception as e:
                self._json(502, {"ok": False, "error": str(e)})
            return
        if path == "/api/show":
            try:
                r = device_call("POST", "/api/show", {}, timeout=6.0)
                poll_once(fetch_styles=False)
                publish_mqtt_state()
                self._json(200, r)
            except Exception as e:
                self._json(502, {"ok": False, "error": str(e)})
            return
        if path == "/api/config":
            try:
                r = device_call("POST", "/api/config", body, timeout=6.0)
                poll_once(fetch_styles=True)
                publish_mqtt_state()
                self._json(200, r)
            except Exception as e:
                self._json(502, {"ok": False, "error": str(e)})
            return
        if path == "/api/refresh":
            poll_once(fetch_styles=True, force_styles=True)
            self._json(200, snapshot())
            return
        if path == "/api/hub/cache/clear":
            cleared = len(_PREVIEW_CACHE)
            _PREVIEW_CACHE.clear()
            self._json(200, {"ok": True, "cleared": cleared})
            return
        self._json(404, {"ok": False, "error": "not found"})


# ---------------- MCP Server (Streamable HTTP + legacy SSE) ----------------
MCP_TOOLS = [
    {
        "name": "clock_status",
        "description": "查询待机时钟设备状态：当前风格、电量、是否充电、WiFi、时钟是否显示中。Get xclock device status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "clock_list_styles",
        "description": "列出待机时钟支持的风格和当前正在使用的风格。List available clock styles.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "clock_set_style",
        "description": "切换待机时钟显示风格。style 可以是英文ID(forest/aurora/gradient/neon/pixel/eink/flip/smart/led)或中文名称(如 极光幻境/霓虹渐变/翻页时钟)。Set clock watch face style.",
        "inputSchema": {
            "type": "object",
            "properties": {"style": {"type": "string", "description": "风格ID或中文名"}},
            "required": ["style"],
        },
    },
    {
        "name": "clock_show_now",
        "description": "立即在设备上显示待机时钟。Show the standby clock on device now.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ha_weather",
        "description": "查询 Home Assistant 天气实体当前天气、温度、湿度。Get weather from Home Assistant.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string", "description": "可选天气实体ID"}},
        },
    },
    {
        "name": "ha_get_state",
        "description": "查询 Home Assistant 指定实体的状态和属性，例如 sensor.indoor_temperature、light.living_room。Get HA entity state.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string", "description": "HA 实体 ID"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "ha_list_entities",
        "description": "列出 Home Assistant 实体（可按 domain 过滤，如 light/switch/sensor/climate）。List HA entities.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "可选域名，如 light、switch、sensor"},
                "limit": {"type": "integer", "description": "最多返回数量，默认 40"},
            },
        },
    },
    {
        "name": "ha_call_service",
        "description": "调用 Home Assistant 服务控制设备，例如开灯/关灯/调空调/开关插座。Call HA service, e.g. domain=light service=turn_on entity_id=light.xxx.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "服务域，如 light/switch/climate/cover/media_player"},
                "service": {"type": "string", "description": "服务名，如 turn_on/turn_off/toggle/set_temperature"},
                "entity_id": {"type": "string", "description": "目标实体ID，可选"},
                "data": {"type": "object", "description": "附加服务参数，可选"},
            },
            "required": ["domain", "service"],
        },
    },
    {
        "name": "ha_dashboard_data",
        "description": "获取待机时钟仪表盘当前使用的天气和传感器数据。Get dashboard weather/sensor data.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

MCP_SAFE_DOMAINS = {
    "light", "switch", "climate", "media_player", "cover", "fan", "lock", "vacuum",
    "scene", "script", "automation", "input_boolean", "input_select", "input_number",
    "input_text", "input_button", "button", "number", "select", "humidifier",
    "water_heater", "notify", "siren", "valve", "lawn_mower", "camera",
}

STYLE_CN_ALIAS = {
    "森系绿植": "forest", "极光幻境": "aurora", "渐变圆体": "gradient",
    "霓虹渐变": "neon", "像素点阵": "pixel", "墨水屏": "eink",
    "翻页时钟": "flip", "渐变手表": "smart", "LED 表盘": "led",
    "LED表盘": "led", "电子鱼缸": "aquarium", "深海鱼缸": "aquarium",
    "鱼缸": "aquarium",
}


def _mcp_find_style(query):
    q = str(query or "").strip()
    if not q:
        return None, None
    low = q.lower()
    if low in STYLE_CN_ALIAS:
        low = STYLE_CN_ALIAS[low]
    data = device_call("GET", "/api/styles", timeout=4.0)
    for s in data.get("styles", []):
        if low == str(s.get("id", "")).lower() or q == s.get("name"):
            return s.get("id"), s.get("name")
    for s in data.get("styles", []):
        if low in str(s.get("id", "")).lower() or q in str(s.get("name", "")):
            return s.get("id"), s.get("name")
    return None, None


def _mcp_call_tool(name, args):
    args = args or {}
    try:
        if name == "clock_status":
            with STATE_LOCK:
                fresh = STATE["online"] and (time.time() - STATE["last_update"] < 10.0) and STATE["device"]
                st = dict(STATE["device"]) if fresh else None
            if st is None:
                st = device_call("GET", "/api/status", timeout=4.0)
            state_cn = {"normal": "待机", "clock": "时钟显示中", "screen_off": "息屏"}.get(st.get("state"), st.get("state"))
            txt = "当前风格：%s（%s）；设备状态：%s；电量：%s%%；充电：%s；WiFi：%s；待机进入时钟：%s秒；显示时长：%s秒" % (
                st.get("style_name", st.get("style")), st.get("style"), state_cn,
                st.get("pct"), "是" if st.get("charging") else "否",
                "已连接" if st.get("wifi") else "未连接",
                st.get("idle_sec"), st.get("clock_sec"))
            return txt, False
        if name == "clock_list_styles":
            with STATE_LOCK:
                cached = dict(STATE["styles"])
                fresh = cached and (time.time() - STATE.get("styles_ts", 0) < STYLES_TTL)
            d = cached if fresh else device_call("GET", "/api/styles", timeout=4.0)
            lines = ["当前风格：%s（%s）" % (d.get("current"), next((s.get("name") for s in d.get("styles", []) if s.get("id") == d.get("current")), ""))]
            for s in d.get("styles", []):
                lines.append("- %s：%s（%s）" % (s.get("id"), s.get("name"), s.get("desc", "")))
            return "\n".join(lines), False
        if name == "clock_set_style":
            sid, sname = _mcp_find_style(args.get("style"))
            if not sid:
                return "未找到风格：%s" % args.get("style"), True
            device_call("POST", "/api/style", {"style": sid}, timeout=6.0)
            poll_once(fetch_styles=True, force_styles=True)
            publish_mqtt_state()
            return "已切换待机时钟风格为：%s（%s）" % (sname or sid, sid), False
        if name == "clock_show_now":
            device_call("POST", "/api/show", {}, timeout=6.0)
            poll_once(fetch_styles=False)
            publish_mqtt_state()
            return "已发送立即显示待机时钟指令", False
        if name == "ha_weather":
            if not HA_API_BASE or not HA_AUTH:
                return "HA API 未配置", True
            states = ha_api_get("/states", timeout=6.0)
            if not isinstance(states, list):
                return "读取 HA 状态失败", True
            eid = str(args.get("entity_id") or HA_WEATHER_ENTITY or "").strip()
            w = None
            for s in states:
                if not isinstance(s, dict):
                    continue
                if eid and s.get("entity_id") == eid:
                    w = s
                    break
                if not eid and str(s.get("entity_id", "")).startswith("weather."):
                    w = s
                    break
            if not w:
                return "未找到天气实体", True
            state = str(w.get("state", ""))
            cond = WEATHER_MAP.get(state.lower(), ("cloud", state))[1]
            attrs = w.get("attributes", {}) or {}
            parts = ["天气：%s（%s）" % (attrs.get("friendly_name") or w.get("entity_id"), cond)]
            if attrs.get("temperature") is not None:
                parts.append("温度：%s%s" % (attrs.get("temperature"), attrs.get("temperature_unit", "")))
            if attrs.get("humidity") is not None:
                parts.append("湿度：%s%%" % attrs.get("humidity"))
            if attrs.get("wind_speed") is not None:
                parts.append("风速：%s%s" % (attrs.get("wind_speed"), attrs.get("wind_speed_unit", "")))
            return "，".join(parts), False
        if name == "ha_get_state":
            eid = str(args.get("entity_id") or "").strip()
            if not eid:
                return "缺少 entity_id", True
            st = ha_api_get("/states/" + quote(eid, safe=""), timeout=5.0)
            if not isinstance(st, dict):
                return "未找到实体：%s" % eid, True
            attrs = st.get("attributes", {}) or {}
            keep = {}
            for k in ("friendly_name", "unit_of_measurement", "device_class", "temperature",
                      "humidity", "current_position", "brightness"):
                if k in attrs:
                    keep[k] = attrs[k]
            if len(json.dumps(attrs, ensure_ascii=False)) < 600:
                keep = attrs
            txt = "%s（%s）状态=%s%s" % (
                st.get("entity_id"), attrs.get("friendly_name", ""), st.get("state"),
                "" if not attrs.get("unit_of_measurement") else " " + str(attrs.get("unit_of_measurement")))
            if keep:
                txt += "；属性=" + json.dumps(keep, ensure_ascii=False)
            return txt, False
        if name == "ha_list_entities":
            domain = str(args.get("domain") or "").strip().lower()
            try:
                limit = int(args.get("limit") or 40)
            except Exception:
                limit = 40
            limit = max(1, min(limit, 200))
            states = ha_api_get("/states", timeout=6.0)
            if not isinstance(states, list):
                return "读取 HA 状态失败", True
            lines = []
            for s in states:
                if not isinstance(s, dict):
                    continue
                eid = str(s.get("entity_id", ""))
                if domain and not eid.startswith(domain + "."):
                    continue
                attrs = s.get("attributes", {}) or {}
                lines.append("%s | %s | %s %s" % (eid, attrs.get("friendly_name", ""),
                                                  s.get("state", ""), attrs.get("unit_of_measurement", "")))
                if len(lines) >= limit:
                    break
            return ("共列出 %d 个实体：\n" % len(lines) + "\n".join(lines)) if lines else "没有匹配的实体", False
        if name == "ha_call_service":
            if not HA_API_BASE or not HA_AUTH:
                return "HA API 未配置", True
            domain = str(args.get("domain") or "").strip().lower()
            service = str(args.get("service") or "").strip().lower()
            if domain not in MCP_SAFE_DOMAINS:
                return "不允许调用该服务域：%s" % domain, True
            if not service:
                return "缺少 service 参数", True
            payload = args.get("data") if isinstance(args.get("data"), dict) else {}
            payload = dict(payload)
            eid = args.get("entity_id")
            if eid and "entity_id" not in payload:
                payload["entity_id"] = eid
            result, err = ha_api_post("/services/%s/%s" % (domain, service), payload, timeout=6.0)
            if err:
                return "调用失败：%s" % err, True
            return "已调用 %s.%s%s" % (domain, service, "" if not eid else "（%s）" % eid), False
        if name == "ha_dashboard_data":
            d = refresh_dashboard(force=True)
            with STATE_LOCK:
                payload = dict(STATE.get("dashboard", {}))
            if not payload:
                return "暂无仪表盘数据（HA API 未配置或读取失败）", True
            return json.dumps(payload, ensure_ascii=False), False
        return "未知工具：%s" % name, True
    except Exception as e:
        return "执行失败：%s" % e, True


def _mcp_process_message(msg):
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if method.startswith("notifications/"):
        return None
    result = None
    error = None
    if method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        result = {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "xclock-ha-mcp", "version": "1.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        tname = str(params.get("name") or "")
        text, is_err = _mcp_call_tool(tname, params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": text}], "isError": bool(is_err)}
    elif method in ("resources/list",):
        result = {"resources": []}
    elif method in ("prompts/list",):
        result = {"prompts": []}
    else:
        error = {"code": -32601, "message": "Method not found: %s" % method}
    if mid is None and method.startswith("notifications/"):
        return None
    resp = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        resp["error"] = error
    else:
        resp["result"] = result
    return resp


MCP_SSE_SESSIONS = {}


# ---------------- 闹钟内容语音播报（服务端 TTS，不占设备存储） ----------------
# 设备端只保存 tts_base 地址，到点按标题请求 :8095/tts?text=... 拉取 16kHz 32kbps MP3（缓存于 /data）。
_XCLOCK_PARSED = urlparse(XCLOCK_URL)
_DEVICE_HOST_FOR_TTS = _XCLOCK_PARSED.hostname or os.environ.get("XIAOZHI_DEVICE_HOST", "").strip()
_XWEBD_PORT_FOR_TTS = int(OPTS.get("xwebd_port") or os.environ.get("XIAOZHI_XWEBD_PORT") or 8080)
TTS_DIR = os.path.join("/data" if os.path.isdir("/data") else tempfile.gettempdir(), "alarm_tts")
TTS_VOICES = ("zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural")
TTS_LOCK = threading.Lock()


def _tts_cache_path(text):
    key = hashlib.sha1(("v2|" + "|".join(TTS_VOICES) + "|" + text).encode("utf-8")).hexdigest()
    return os.path.join(TTS_DIR, key + ".mp3")


async def _edge_tts_save(text, voice, path):
    import edge_tts
    comm = edge_tts.Communicate(text, voice, rate="+0%", volume="+0%")
    await comm.save(path)


def tts_get_mp3(text):
    """按文本生成/读取缓存 MP3，返回本地文件路径；失败返回 None。"""
    text = (text or "").strip()
    if not text:
        return None
    text = text[:90]
    os.makedirs(TTS_DIR, exist_ok=True)
    path = _tts_cache_path(text)
    if os.path.exists(path) and os.path.getsize(path) > 200:
        return path
    with TTS_LOCK:
        if os.path.exists(path) and os.path.getsize(path) > 200:
            return path
        raw = path + ".raw.mp3"
        conv = path + ".tmp.mp3"
        try:
            for voice in TTS_VOICES:
                try:
                    if os.path.exists(raw):
                        os.remove(raw)
                    async def _run(v=voice):
                        await asyncio.wait_for(_edge_tts_save(text, v, raw), timeout=15)
                    asyncio.run(_run())
                except Exception as e:
                    log("tts voice %s failed: %s" % (voice, str(e)[:120]))
                if os.path.exists(raw) and os.path.getsize(raw) > 200:
                    break
            if not os.path.exists(raw) or os.path.getsize(raw) <= 200:
                return None
            ffmpeg_ok = False
            try:
                if os.path.exists(conv):
                    os.remove(conv)
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", raw,
                     "-ar", "16000", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "32k", conv],
                    timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                ffmpeg_ok = os.path.exists(conv) and os.path.getsize(conv) > 200
            except Exception as e:
                log("tts ffmpeg failed: %s" % str(e)[:120])
            if ffmpeg_ok:
                os.replace(conv, path)
            else:
                # 没有 ffmpeg 时退回原始 edge-tts MP3（仍可播放）
                os.replace(raw, path)
            log("tts generated len=%d size=%d" % (len(text), os.path.getsize(path)))
            return path
        except Exception as e:
            log("tts error: %s" % str(e)[:160])
            return None
        finally:
            for p in (raw, conv):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass


def _detect_alarm_tts_base():
    override = str(OPTS.get("alarm_tts_base") or os.environ.get("ALARM_TTS_BASE") or "").strip()
    if override:
        return override.rstrip("/")
    # 1) HA Supervisor 主机网络接口（拿到宿主机局域网 IP）
    if SUPERVISOR_TOKEN:
        try:
            req = urllib.request.Request(
                "http://supervisor/network/info",
                headers={"Authorization": "Bearer " + SUPERVISOR_TOKEN})
            with urllib.request.urlopen(req, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            d = data.get("data", data) if isinstance(data, dict) else {}
            cands = []
            for it in (d.get("interfaces") or []):
                if not isinstance(it, dict):
                    continue
                ipv4 = it.get("ipv4") or {}
                if not ipv4.get("enabled", True):
                    continue
                addrs = ipv4.get("address") or []
                if isinstance(addrs, str):
                    addrs = [addrs]
                for a in addrs:
                    ip = str(a).split("/")[0]
                    try:
                        ipaddress.ip_address(ip)
                    except Exception:
                        continue
                    if ip.startswith("127.") or ip.startswith("169.254."):
                        continue
                    try:
                        # 跳过 Docker/Supervisor 内部网段（172.16.0.0/12），设备无法回访
                        if ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12"):
                            continue
                    except Exception:
                        continue
                    cands.append(ip)
            for ip in cands:
                if ip.startswith("192.168.") or ip.startswith("10."):
                    return "http://%s:%d/tts" % (ip, MCP_PORT)
            for ip in cands:
                return "http://%s:%d/tts" % (ip, MCP_PORT)
        except Exception as e:
            log("tts lan detect (supervisor) failed: %s" % str(e)[:120])
    # 1.5) 读取设备现有可达地址（sing.conf music_base），避免容器桥接地址不可达
    try:
        if _DEVICE_HOST_FOR_TTS:
            u = "http://%s:%d/api/files/download?path=%%2Fvar%%2Fupgrade%%2Fsing.conf" % (_DEVICE_HOST_FOR_TTS, _XWEBD_PORT_FOR_TTS)
            with urllib.request.urlopen(u, timeout=5) as r:
                txt = r.read().decode("utf-8", "replace")
            m = re.search(r"(?m)^\s*music_base\s*=\s*http://([^/:\s]+)(?::(\d+))?", txt)
            if m:
                try:
                    ip = m.group(1)
                    port = int(m.group(2) or 80)
                    if not (ip.startswith("127.") or ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12")):
                        return "http://%s:%d/tts" % (ip, port)
                except Exception:
                    pass
    except Exception:
        pass
    # 2) 用访问设备的本地源地址推断
    try:
        if _DEVICE_HOST_FOR_TTS:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((_DEVICE_HOST_FOR_TTS, _XWEBD_PORT_FOR_TTS))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                try:
                    if ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12"):
                        ip = ""
                except Exception:
                    pass
                if ip:
                    return "http://%s:%d/tts" % (ip, MCP_PORT)
    except Exception:
        pass
    return ""


def alarm_tts_sync_loop():
    """把 HA 控制台 TTS 地址同步到设备闹钟插件配置（tts_base），设备到点即可拉取内容语音。"""
    last = ""
    while True:
        try:
            base = _detect_alarm_tts_base()
            if base and _DEVICE_HOST_FOR_TTS:
                url = "http://%s:%d/api/plugin/alarm/config" % (_DEVICE_HOST_FOR_TTS, _XWEBD_PORT_FOR_TTS)
                req = urllib.request.Request(
                    url, data=json.dumps({"tts_base": base}).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    r.read()
                if base != last:
                    log("alarm tts_base synced -> %s" % base)
                    last = base
        except Exception:
            pass
        time.sleep(30 if last else 5)


class MCPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "xclock-mcp/1.0"

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id")
        self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except Exception:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        if path.startswith("/api/lanchat/"):
            try:
                if lanchat.handle_post(self, parsed, raw):
                    return
                self._json(404, {"ok": False, "error": "lanchat api not found"})
            except Exception as e:
                self._json(500, {"ok": False, "error": str(e)})
            return
        try:
            msg = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            return
        if isinstance(msg, list):
            responses = []
            for m in msg:
                r = _mcp_process_message(m)
                if r is not None:
                    responses.append(r)
            resp = responses
        else:
            resp = _mcp_process_message(msg)
        if path == "/messages":
            qs = parse_qs(parsed.query)
            sid = (qs.get("session_id") or [None])[0]
            with MCP_SSE_LOCK:
                q = MCP_SSE_SESSIONS.get(sid)
            if q is not None and resp is not None:
                q.put(resp)
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return
        if path not in ("/mcp", "/"):
            self._json(404, {"error": "not found"})
            return
        if resp is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return
        self._json(200, resp)

    def _sse_stream(self, sid, send_endpoint):
        q = queue.Queue()
        with MCP_SSE_LOCK:
            MCP_SSE_SESSIONS[sid] = q
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if send_endpoint:
                data = "event: endpoint\ndata: /messages?session_id=%s\n\n" % sid
                self.wfile.write(data.encode("utf-8"))
                self.wfile.flush()
            else:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
            while True:
                try:
                    item = q.get(timeout=15)
                    data = "event: message\ndata: %s\n\n" % json.dumps(item, ensure_ascii=False)
                    self.wfile.write(data.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except Exception:
            pass
        finally:
            with MCP_SSE_LOCK:
                MCP_SSE_SESSIONS.pop(sid, None)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/lanchat/"):
            try:
                if lanchat.handle_get(self, parsed):
                    return
                self._json(404, {"ok": False, "error": "lanchat api not found"})
            except Exception as e:
                self._json(500, {"ok": False, "error": str(e)})
            return
        # ---------- 歌曲库（给小智唱歌 MCP 工具：HA 存歌、设备按需下载一首） ----------
        if path == "/music/list.txt":
            try:
                text = music_store.list_titles_text(30) or "暂无歌曲"
            except Exception as e:
                text = "歌曲列表读取失败：%s" % str(e)[:80]
            body = (text + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass
            self.close_connection = True
            return
        if path == "/music/list":
            try:
                self._json(200, {"ok": True, "songs": music_store.list_songs()})
            except Exception as e:
                self._json(500, {"ok": False, "error": str(e)})
            return
        if path == "/music/queue":
            try:
                songs = music_store.list_songs()
                out = []
                for s in songs[:120]:
                    item = {
                        "id": str(s.get("id") or ""),
                        "title": str(s.get("title") or ""),
                        "singer": str(s.get("singer") or ""),
                        "duration": int(round(float(s.get("duration") or 0))),
                    }
                    if s.get("favorite"):
                        item["favorite"] = True
                    out.append(item)
                self._json(200, {"ok": True, "total": len(songs), "songs": out})
            except Exception as e:
                self._json(500, {"ok": False, "error": str(e)[:160]})
            return
        if path == "/music/resolve":
            qs = parse_qs(parsed.query)
            q = (qs.get("q") or [""])[0]
            try:
                song = music_store.resolve_song(q)
                if not song and miyin_source.is_enabled():
                    song = miyin_source.resolve_to_library(q)
            except Exception as e:
                print("[miyin] resolve error: %s" % str(e)[:160], flush=True)
                song = None
            if not song:
                self._json(404, {"ok": False, "error": "song not found"})
                return
            self._json(200, {
                "ok": True,
                "id": song["id"],
                "title": song["title"],
                "path": song["path"],
                "size": song["size"],
                "duration": song.get("duration", 0),
            })
            return
        if path.startswith("/music/file/"):
            name = unquote(path[len("/music/file/"):])
            item = music_store.get_song_file(name)
            if not item:
                self._json(404, {"ok": False, "error": "song file not found"})
                return
            try:
                with open(item["path"], "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                pass
            self.close_connection = True
            return
        if path == "/tts":
            qs = parse_qs(parsed.query)
            text = (qs.get("text") or [""])[0]
            if not text.strip() or len(text) > 120:
                self._json(400, {"ok": False, "error": "text required"})
                return
            mp3_path = None
            try:
                mp3_path = tts_get_mp3(text)
            except Exception as e:
                log("tts endpoint error: %s" % str(e)[:160])
            if not mp3_path or not os.path.exists(mp3_path):
                self._json(502, {"ok": False, "error": "tts unavailable"})
                return
            try:
                with open(mp3_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                pass
            self.close_connection = True
            return
        if path == "/health":
            self._json(200, {"ok": True, "service": "xclock-mcp", "ha_bridge": bool(HA_API_BASE and HA_AUTH)})
            return
        if path in ("/sse", "/"):
            self._sse_stream(uuid.uuid4().hex, True)
            return
        if path == "/mcp":
            self._sse_stream(uuid.uuid4().hex, False)
            return
        self._json(404, {"error": "not found"})


MCP_SSE_LOCK = threading.Lock()


def run_mcp_server():
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", MCP_PORT), MCPHandler)
        log("MCP server listening on :%d (/mcp streamable, /sse legacy)" % MCP_PORT)
        httpd.serve_forever()
    except Exception as e:
        log("MCP server failed on :%d: %s" % (MCP_PORT, e))


def main():
    if AUTO_DISCOVER:
        u = urlparse(XCLOCK_URL)
        host = u.hostname
        if not host or not probe_xclock(host, u.port or 8090, timeout=1.5):
            auto_discover_if_needed(force=False)
    log("xclock-hub listening on :%d -> device %s" % (HUB_PORT, XCLOCK_URL))
    poll_once(fetch_styles=True)
    if HA_API_BASE and HA_AUTH:
        refresh_dashboard()
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=run_mcp_server, daemon=True).start()
    threading.Thread(target=alarm_tts_sync_loop, daemon=True).start()
    start_mqtt()
    httpd = ThreadingHTTPServer(("0.0.0.0", HUB_PORT), HubHandler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
