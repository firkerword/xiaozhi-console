#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""觅音（MiYinMusic）在线歌源适配。

觅音服务端已内置 pdone/lx-music-source 洛雪音源沙箱，并对外提供设备 API v1：
  GET  /api/v1/search?q=...&platform=wy&limit=5
  POST /api/v1/playback  {"song": <完整歌曲对象>, "quality": "128k", "fallback": true}

本地歌曲库没有匹配时，由本模块调用觅音搜索并解析播放直链，下载后复用
music_store 的 ffmpeg 转码（16kHz 单声道 32kbps MP3）写入 HA 歌曲库，
设备端仍通过现有 /music/resolve + /music/file/<id>.mp3 播放，不直接访问音源。
"""
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import music_store
import free_source

logger = logging.getLogger("xiaozhi.miyin")

CONFIG_PATH = os.environ.get("XIAOZHI_MIYIN_CONFIG") or os.path.join(
    "/data" if os.path.isdir("/data") else tempfile.gettempdir(),
    "xiaozhi_miyin.json",
)
LOCK = threading.RLock()
PLATFORMS = ("wy", "tx", "kw", "kg", "mg")
QUALITIES = ("128k", "320k", "flac")
QWEX_PLATFORMS = ("wy", "kw", "kg", "tx")
PROVIDERS = ("auto", "free", "qwex", "miyinmusic")
RANDOM_WORDS = set(getattr(music_store, "RANDOM_WORDS", set()))
MAX_DOWNLOAD_BYTES = 35 * 1024 * 1024
RESOLVE_DEADLINE_SEC = 6.6


class MiYinError(Exception):
    def __init__(self, message, status=0, code=""):
        super().__init__(message)
        self.status = status
        self.code = code or ""


def _default_config():
    return {
        "enabled": False,
        "provider": "auto",
        "base_url": "",
        "api_key": "",
        "platform": "auto",
        "quality": "128k",
        "fallback": True,
        "cache_max": 20,
    }


def _clean_key(raw):
    s = str(raw or "").strip()
    if s[:7].lower() == "bearer ":
        s = s[7:].strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    s = re.sub(r"\s+", "", s)
    return s


def _mask_key(key):
    s = str(key or "")
    if not s:
        return ""
    if len(s) <= 10:
        return s[:2] + "…" + s[-2:]
    return s[:7] + "…" + s[-4:]


def load_config():
    cfg = _default_config()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if "enabled" in data:
                cfg["enabled"] = bool(data.get("enabled"))
            if "provider" in data:
                p = str(data.get("provider") or "auto").strip().lower()
                cfg["provider"] = p if p in PROVIDERS else "auto"
            if "base_url" in data:
                cfg["base_url"] = str(data.get("base_url") or "").strip().rstrip("/")
            if "api_key" in data:
                cfg["api_key"] = str(data.get("api_key") or "").strip()
            if "platform" in data:
                p = str(data.get("platform") or "auto").strip().lower()
                cfg["platform"] = p if p in PLATFORMS or p == "auto" else "auto"
            if "quality" in data:
                q = str(data.get("quality") or "128k").strip().lower()
                cfg["quality"] = q if q in QUALITIES else "128k"
            if "fallback" in data:
                cfg["fallback"] = bool(data.get("fallback"))
            try:
                cm = int(data.get("cache_max", 20))
                cfg["cache_max"] = max(1, min(100, cm))
            except Exception:
                cfg["cache_max"] = 20
    except Exception:
        pass
    return cfg


def public_config():
    cfg = load_config()
    return {
        "enabled": bool(cfg["enabled"]),
        "provider": cfg["provider"],
        "base_url": cfg["base_url"],
        "has_key": bool(cfg["api_key"]),
        "api_key_masked": _mask_key(cfg["api_key"]),
        "platform": cfg["platform"],
        "quality": cfg["quality"],
        "fallback": bool(cfg["fallback"]),
        "cache_max": int(cfg["cache_max"]),
        "platforms": list(PLATFORMS),
        "qualities": list(QUALITIES),
    }


def _validate_base_url(url):
    u = str(url or "").strip().rstrip("/")
    if not u:
        return ""
    if not re.match(r"^https?://[^\s/]+", u):
        raise ValueError("觅音地址需以 http:// 或 https:// 开头")
    return u


def save_config(update):
    if not isinstance(update, dict):
        raise ValueError("参数格式错误")
    with LOCK:
        cfg = load_config()
        if "enabled" in update:
            cfg["enabled"] = bool(update.get("enabled"))
        if "provider" in update:
            p = str(update.get("provider") or "auto").strip().lower()
            cfg["provider"] = p if p in PROVIDERS else "auto"
        if "base_url" in update:
            cfg["base_url"] = _validate_base_url(update.get("base_url"))
        if update.get("clear_key"):
            cfg["api_key"] = ""
        elif "api_key" in update:
            key = _clean_key(update.get("api_key"))
            if key:
                cfg["api_key"] = key
        if "platform" in update:
            p = str(update.get("platform") or "auto").strip().lower()
            cfg["platform"] = p if p in PLATFORMS or p == "auto" else "auto"
        if "quality" in update:
            q = str(update.get("quality") or "128k").strip().lower()
            cfg["quality"] = q if q in QUALITIES else "128k"
        if "fallback" in update:
            cfg["fallback"] = bool(update.get("fallback"))
        if "cache_max" in update:
            try:
                cm = int(update.get("cache_max", 20))
            except Exception:
                cm = 20
            cfg["cache_max"] = max(1, min(100, cm))
        parent = os.path.dirname(CONFIG_PATH)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, CONFIG_PATH)
    return public_config()


def is_enabled():
    cfg = load_config()
    if not cfg.get("enabled"):
        return False
    if str(cfg.get("provider") or "auto").lower() == "free":
        return True
    return bool(cfg.get("base_url"))


def _merge_override(base_cfg, overrides):
    cfg = dict(base_cfg)
    if not isinstance(overrides, dict):
        return cfg
    if "provider" in overrides:
        p = str(overrides.get("provider") or "auto").strip().lower()
        cfg["provider"] = p if p in PROVIDERS else "auto"
    if "base_url" in overrides and str(overrides.get("base_url") or "").strip():
        cfg["base_url"] = _validate_base_url(overrides.get("base_url"))
    if "api_key" in overrides and str(overrides.get("api_key") or "").strip():
        key = _clean_key(overrides.get("api_key"))
        if key:
            cfg["api_key"] = key
    if "platform" in overrides:
        p = str(overrides.get("platform") or "auto").strip().lower()
        cfg["platform"] = p if p in PLATFORMS or p == "auto" else "auto"
    if "quality" in overrides:
        q = str(overrides.get("quality") or "128k").strip().lower()
        cfg["quality"] = q if q in QUALITIES else "128k"
    if "fallback" in overrides:
        cfg["fallback"] = bool(overrides.get("fallback"))
    return cfg


def _redact(text, cfg):
    out = str(text or "")
    key = str(cfg.get("api_key") or "")
    if key:
        out = out.replace(key, "***")
    out = re.sub(r"myk_[A-Za-z0-9_\-]+", "myk_***", out)
    out = re.sub(r"mcp_[A-Za-z0-9_\-]+", "mcp_***", out)
    return out


def _api_base(cfg):
    b = str(cfg.get("base_url") or "").strip().rstrip("/")
    # 兼容直接粘贴完整接口地址：/api/v1/mcp、/api/v1/search?....、/api/mcp
    if "/api/v1" in b:
        b = b[:b.index("/api/v1") + len("/api/v1")]
        return b
    for suffix in ("/api/mcp", "/mcp", "/api"):
        if b.endswith(suffix):
            b = b[:-len(suffix)].rstrip("/")
            break
    return b + "/api/v1"


def _http(cfg, method, path, body=None, timeout=10.0):
    if not cfg.get("base_url"):
        raise MiYinError("尚未配置觅音地址")
    if not cfg.get("api_key"):
        raise MiYinError("尚未配置觅音设备密钥")
    url = _api_base(cfg) + path
    headers = {
        "Authorization": "Bearer " + cfg["api_key"],
        "Accept": "application/json",
        "User-Agent": "xiaozhi-console/1.0",
    }
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    status = 0
    ctype = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        code, msg = "", ""
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
            err = obj.get("error") if isinstance(obj, dict) else None
            if isinstance(err, dict):
                code = str(err.get("code") or "")
                msg = str(err.get("message") or "")
            elif isinstance(err, str):
                msg = err
        except Exception:
            pass
        if not msg:
            msg = "觅音接口 HTTP %d" % e.code
        raise MiYinError(_redact(msg, cfg), status=e.code, code=code)
    except Exception as e:
        raise MiYinError(_redact("连接觅音失败：%s" % e, cfg))
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        text = raw.decode("utf-8", "replace")
        snippet = re.sub(r"\s+", " ", _redact(text, cfg)).strip()
        low = text[:600].lower()
        if "<html" in low or "<!doctype" in low or "text/html" in ctype:
            msg = ("觅音地址返回了网页而不是接口（HTTP %d）；请填写觅音服务直连地址"
                   "（如 http://192.168.1.88:3000），不要填飞牛应用网关入口 /app/..." % status)
        elif snippet:
            hint = ""
            if "invalid token" in snippet.lower() or "unauthorized" in snippet.lower():
                hint = "；可能是飞牛应用网关拦截，请改用觅音服务直连地址和端口"
            msg = "觅音接口返回非 JSON 内容：%s（HTTP %d）%s" % (snippet[:120], status, hint)
        else:
            msg = "觅音返回的不是 JSON（HTTP %d）" % status
        raise MiYinError(msg)
    if isinstance(obj, dict) and obj.get("error"):
        err = obj.get("error")
        if isinstance(err, dict):
            raise MiYinError(_redact(err.get("message") or "觅音返回错误", cfg),
                             code=str(err.get("code") or ""))
        raise MiYinError(_redact(str(err), cfg))
    return obj if isinstance(obj, dict) else {}


# ---------------------------------------------------------------------------
# qwex888/miyin（Nuxt 版觅音，默认端口 18980）Web API 适配
#   POST /api/auth/login {"token": AUTH_TOKEN} -> miyin_session cookie
#   POST /api/search {"platform", "keyword", "page"}
#   POST /api/preview {"platform", "musicInfo", "quality", "sourceId"?} -> {url}
# ---------------------------------------------------------------------------

def _qwex_base(cfg):
    b = str(cfg.get("base_url") or "").strip().rstrip("/")
    for suffix in ("/api/mcp", "/api/health", "/api/search", "/api/preview", "/api/auth/login", "/api"):
        if b.endswith(suffix):
            b = b[:-len(suffix)].rstrip("/")
            break
    return b


def _qwex_raw(cfg, method, path, body=None, timeout=10.0, cookie=None):
    if not cfg.get("base_url"):
        raise MiYinError("尚未配置觅音地址")
    url = _qwex_base(cfg) + path
    headers = {
        "Accept": "application/json",
        "User-Agent": "xiaozhi-console/1.0",
    }
    if cookie:
        headers["Cookie"] = "miyin_session=" + cookie
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    status = 0
    ctype = ""
    resp_headers = None
    raw = b""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            resp_headers = resp.headers
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        msg = ""
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(obj, dict):
                msg = str(obj.get("statusMessage") or obj.get("message") or "")
                err = obj.get("error")
                if not msg and isinstance(err, dict):
                    msg = str(err.get("message") or "")
                elif not msg and isinstance(err, str):
                    msg = err
        except Exception:
            pass
        if not msg:
            txt = re.sub(r"\s+", " ", raw.decode("utf-8", "replace")).strip()
            if txt and len(txt) <= 120 and "<html" not in txt[:80].lower():
                msg = txt
        if not msg:
            msg = "觅音接口 HTTP %d" % e.code
        raise MiYinError(_redact(msg, cfg), status=e.code)
    except Exception as e:
        raise MiYinError(_redact("连接觅音失败：%s" % e, cfg))
    return status, raw, ctype, resp_headers


def _qwex_json(cfg, method, path, body=None, timeout=10.0, cookie=None):
    status, raw, ctype, headers = _qwex_raw(cfg, method, path, body, timeout, cookie)
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        text = raw.decode("utf-8", "replace")
        snippet = re.sub(r"\s+", " ", _redact(text, cfg)).strip()
        low = text[:600].lower()
        if "<html" in low or "<!doctype" in low or "text/html" in ctype:
            msg = ("觅音地址返回了网页而不是接口（HTTP %d）；请填写觅音服务直连地址"
                   "（qwex/miyin Docker 默认 http://192.168.1.88:18980），不要填飞牛应用网关 /app/miyin" % status)
        elif "invalid token" in snippet.lower():
            msg = ("飞牛应用网关返回 invalid token，HA 后台不能直接访问 /app/miyin；"
                   "请改用觅音 Docker 直连端口（如 http://192.168.1.88:18980）或飞牛反向代理直连地址")
        elif snippet:
            msg = "觅音接口返回非 JSON 内容：%s（HTTP %d）" % (snippet[:120], status)
        else:
            msg = "觅音返回的不是 JSON（HTTP %d）" % status
        raise MiYinError(msg)
    if isinstance(obj, dict) and obj.get("error") and not obj.get("jsonrpc"):
        err = obj.get("error")
        if isinstance(err, dict):
            raise MiYinError(_redact(str(err.get("message") or "觅音返回错误"), cfg),
                             code=str(err.get("code") or ""))
        raise MiYinError(_redact(str(err), cfg))
    return obj if isinstance(obj, dict) else {}


def _qwex_login(cfg, timeout=4.0):
    key = str(cfg.get("api_key") or "").strip()
    # mcp_ 是 qwex 的 MCP 服务令牌，不是网页访问口令；避免误把旧 MCP 令牌当口令发送
    if not key or key.startswith("mcp_"):
        return ""
    try:
        status, raw, ctype, headers = _qwex_raw(
            cfg, "POST", "/api/auth/login", {"token": key}, timeout=timeout)
    except MiYinError as e:
        m = str(e)
        if "未启用口令" in m or "未启用" in m:
            return ""
        if "口令错误" in m or e.status == 401:
            raise MiYinError("觅音访问口令不正确（请填觅音设置页的访问口令，不是 mcp_ 令牌）")
        raise
    cookie = ""
    if headers is not None:
        try:
            vals = headers.get_all("Set-Cookie") or []
        except Exception:
            vals = []
        for v in vals:
            m = re.search(r"miyin_session=([^;,\s]+)", v)
            if m:
                cookie = m.group(1)
                break
    return cookie


def _qwex_platforms_for(cfg):
    p = str(cfg.get("platform") or "auto").lower()
    if p in QWEX_PLATFORMS:
        return [p]
    return list(QWEX_PLATFORMS)


def _qwex_quality_ladder(cfg):
    q = str(cfg.get("quality") or "128k").lower()
    fb = bool(cfg.get("fallback", True))
    if q == "flac":
        seq = ["flac", "320k", "128k"]
    elif q == "320k":
        seq = ["320k", "128k"]
    elif q == "flac24bit":
        seq = ["flac24bit", "flac", "320k", "128k"]
    else:
        seq = ["128k"]
    return seq if fb else seq[:1]


def _probe_qwex_health(cfg, timeout=2.5):
    if not cfg.get("base_url"):
        return False
    try:
        status, raw, ctype, headers = _qwex_raw(cfg, "GET", "/api/health", timeout=timeout)
        obj = json.loads(raw.decode("utf-8", "replace"))
        if isinstance(obj, dict) and (obj.get("service") == "miyin" or
                                      (obj.get("ok") is True and "memory" in obj)):
            return True
    except Exception:
        pass
    return False


def detect_provider(cfg):
    p = str(cfg.get("provider") or "auto").strip().lower()
    if p in ("free", "qwex", "miyinmusic"):
        return p
    key = str(cfg.get("api_key") or "")
    base = str(cfg.get("base_url") or "")
    if key.startswith("myk_"):
        return "miyinmusic"
    if _probe_qwex_health(cfg):
        return "qwex"
    if key.startswith("mcp_") or "/app/miyin" in base.lower():
        return "qwex"
    return "miyinmusic"


def _qwex_test(cfg):
    health = _qwex_json(cfg, "GET", "/api/health", timeout=6.0)
    if not (health.get("ok") is True or health.get("service") == "miyin"):
        raise MiYinError("该地址不是 qwex/miyin 觅音服务")
    cookie = _qwex_login(cfg, timeout=5.0)
    try:
        me = _qwex_json(cfg, "GET", "/api/auth/me", timeout=6.0, cookie=cookie)
    except MiYinError as e:
        if e.status == 401:
            raise MiYinError("觅音需要访问口令：请填写觅音设置页的访问口令（未设置口令则留空）")
        raise
    sources = []
    warning = ""
    try:
        src = _qwex_json(cfg, "GET", "/api/sources", timeout=6.0, cookie=cookie)
        items = src.get("items") or []
        sources = [x for x in items if isinstance(x, dict)]
    except Exception as e:
        logger.info("qwex /api/sources failed: %s", _redact(str(e), cfg))
    if not sources:
        warning = "觅音尚未导入可用洛雪音源，在线点歌会失败；请先在觅音「音源管理」导入音源"
    return {
        "ok": True,
        "provider": "qwex",
        "base_url": cfg.get("base_url", ""),
        "username": str(me.get("user") or ""),
        "role": str(me.get("user") or ""),
        "permissions": ["search", "preview"],
        "platforms": list(QWEX_PLATFORMS),
        "qualities": list(QUALITIES),
        "sources": len(sources),
        "warning": warning,
        "media_url_mode": "direct",
    }


def _qwex_resolve(cfg, q):
    deadline = time.time() + RESOLVE_DEADLINE_SEC
    last_err = None
    try:
        cookie = _qwex_login(cfg, timeout=min(4.0, max(1.0, deadline - time.time())))
    except Exception as e:
        logger.warning("miyin qwex login failed: %s", _redact(str(e), cfg))
        return None
    for platform in _qwex_platforms_for(cfg):
        if time.time() >= deadline:
            break
        try:
            res = _qwex_json(cfg, "POST", "/api/search",
                             {"platform": platform, "keyword": q[:100], "page": 1},
                             timeout=min(5.0, max(1.0, deadline - time.time())), cookie=cookie)
            items = res.get("items") or []
        except Exception as e:
            last_err = e
            continue
        for item in items[:4]:
            if not isinstance(item, dict):
                continue
            dur = _song_duration(item)
            if dur and dur < 15:
                continue
            song_platform = str(item.get("platform") or platform)
            music_info = item.get("musicInfo") if isinstance(item.get("musicInfo"), dict) else item
            for quality in _qwex_quality_ladder(cfg):
                if time.time() >= deadline:
                    break
                body = {"platform": song_platform, "musicInfo": music_info, "quality": quality}
                if item.get("sourceId"):
                    body["sourceId"] = item.get("sourceId")
                try:
                    media = _qwex_json(cfg, "POST", "/api/preview", body,
                                       timeout=min(8.0, max(1.0, deadline - time.time() + 1.5)),
                                       cookie=cookie)
                except Exception as e:
                    last_err = e
                    continue
                url = media.get("url")
                if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                    last_err = MiYinError("觅音未返回播放直链")
                    continue
                try:
                    data = _download_source(url, cfg, timeout=min(16.0, max(2.0, deadline - time.time() + 4.0)))
                    name = str(item.get("title") or item.get("name") or q).strip() or q
                    aliases = _song_aliases(item)
                    title = music_store._sanitize_title(name) or q[:80]
                    entry = music_store.add_song(
                        "miyin_%s%s" % (song_platform, _detect_ext(data)), data,
                        title=title, aliases=aliases,
                        extra={
                            "source": "miyin",
                            "miyin_provider": "qwex",
                            "miyin_platform": song_platform,
                            "miyin_song_name": name[:120],
                            "miyin_singer": str(item.get("artist") or item.get("singer") or "")[:120],
                            "miyin_quality": str(media.get("quality") or quality or ""),
                        },
                    )
                    try:
                        music_store.prune_online(int(cfg.get("cache_max") or 20))
                    except Exception:
                        pass
                    logger.info("miyin qwex resolve ok: %s (%s/%s) id=%s", title, song_platform,
                                media.get("quality") or quality, entry.get("id"))
                    return entry
                except Exception as e:
                    last_err = e
                    continue
    if last_err:
        logger.warning("miyin qwex resolve failed q=%r: %s", q, _redact(str(last_err), cfg))
    return None


def test_connection(overrides=None):
    cfg = _merge_override(load_config(), overrides or {})
    if detect_provider(cfg) == "free":
        return free_source.test_connection(cfg)
    if detect_provider(cfg) == "qwex":
        return _qwex_test(cfg)
    key_now = str(cfg.get("api_key") or "")
    if key_now.startswith("mcp_"):
        raise MiYinError("这是 qwex 的 MCP 令牌，不能用于 MiyinMusic 设备 API；"
                         "请把接口类型改为 qwex888/miyin 并填写网页访问口令，或改填 myk_ 设备密钥")
    caps = _http(cfg, "GET", "/capabilities", timeout=8.0)
    me = {}
    try:
        me = _http(cfg, "GET", "/me", timeout=8.0)
    except Exception as e:
        logger.info("miyin /me failed (ignored): %s", _redact(str(e), cfg))
    user = me.get("user") if isinstance(me.get("user"), dict) else {}
    key_info = me.get("key") if isinstance(me.get("key"), dict) else {}
    permissions = (caps.get("scopes") or caps.get("permissions") or
                   me.get("scopes") or me.get("permissions") or
                   key_info.get("scopes") or key_info.get("permissions") or [])
    if isinstance(permissions, dict):
        permissions = [k for k, v in permissions.items() if v]
    raw_platforms = caps.get("platforms") or []
    platforms = []
    if isinstance(raw_platforms, dict):
        platforms = list(raw_platforms.keys())
    elif isinstance(raw_platforms, list):
        for it in raw_platforms:
            if isinstance(it, dict):
                pid = it.get("id") or it.get("platform") or it.get("name")
                if pid:
                    platforms.append(str(pid))
            elif isinstance(it, str) and it:
                platforms.append(it)
    qualities = caps.get("qualities") or []
    if isinstance(qualities, dict):
        qualities = list(qualities.keys())
    return {
        "ok": True,
        "provider": "miyinmusic",
        "base_url": cfg.get("base_url", ""),
        "username": str(user.get("username") or me.get("username") or ""),
        "role": str(user.get("role") or me.get("role") or ""),
        "permissions": permissions if isinstance(permissions, list) else [],
        "platforms": platforms if isinstance(platforms, list) else [],
        "qualities": qualities if isinstance(qualities, list) else [],
        "media_url_mode": str(caps.get("mediaUrlMode") or caps.get("media_url_mode") or ""),
    }


def _clean_query(q):
    s = str(q or "").strip()
    # 语音点歌常带整句（如“我就想听XX，再给我搜一下。”），先取第一个短句
    s = re.sub(r"[，。！？；、,.!?;]+.*$", "", s).strip()
    s = re.sub(r"^[《「【\"'“”‘’\s]+|[》」】\"'“”‘’\s]+$", "", s).strip()
    prev = None
    while prev != s:
        prev = s
        s = re.sub(
            r"^(?:请|麻烦|帮我|给我|我就想听|我就想|我想听|想听|我要听|我要|"
            r"播放一下|播放歌曲|播放|放一首|放首|唱一首|唱首|来一首|来首|来一首歌|"
            r"唱|放|搜索一下|搜索|搜一下|搜|查找一下|查找|找一下|找一首|找歌|找|"
            r"查一下|查|听一下|听)+",
            "", s).strip()
        s = re.sub(
            r"(?:这首歌|这首歌曲|歌曲|的歌|再给我搜一下|再搜一下|帮我搜一下|给我搜一下|"
            r"再搜搜|再搜|搜一下|找一下|查一下|听一下|一下|吧|呀|啊|呢|嘛)$",
            "", s).strip()
    s = re.sub(r"[，。！？；、,.!?;：:]+", " ", s).strip()
    return s or str(q or "").strip()


def _song_duration(song):
    raw = song.get("interval") if isinstance(song, dict) else None
    if raw is None:
        raw = song.get("duration") if isinstance(song, dict) else None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v / 1000.0 if v > 10000 else v
    s = str(raw or "").strip()
    if not s:
        return 0.0
    if ":" in s:
        total = 0.0
        try:
            for part in s.split(":"):
                total = total * 60 + float(part)
            return total
        except Exception:
            return 0.0
    try:
        v = float(s)
        return v / 1000.0 if v > 10000 else v
    except Exception:
        return 0.0


def _detect_ext(data):
    head = data[:16] if isinstance(data, (bytes, bytearray)) else b""
    if head.startswith(b"fLaC"):
        return ".flac"
    if head.startswith(b"OggS"):
        return ".ogg"
    if head.startswith(b"RIFF"):
        return ".wav"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return ".mp3"
    if head.startswith(b"ftyp"):
        return ".m4a"
    return ".mp3"


def _download_source(url, cfg, timeout=18.0):
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise MiYinError("音源直链无效")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "*/*",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                raise MiYinError("音源返回的不是音频内容（%s）" % ctype[:40])
            clen = resp.headers.get("Content-Length")
            if clen and clen.isdigit() and int(clen) > MAX_DOWNLOAD_BYTES:
                raise MiYinError("音源文件过大")
            buf = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_DOWNLOAD_BYTES:
                    raise MiYinError("音源文件超过大小限制")
    except MiYinError:
        raise
    except Exception as e:
        raise MiYinError(_redact("下载音源失败：%s" % e, cfg))
    if len(buf) < 200:
        raise MiYinError("音源文件为空")
    return bytes(buf)


def _platforms_for(cfg):
    p = str(cfg.get("platform") or "auto").lower()
    if p in PLATFORMS:
        return [p]
    return list(PLATFORMS)


def _song_aliases(song):
    name = str(song.get("name") or song.get("title") or "").strip()
    singer = str(song.get("singer") or song.get("artist") or "").strip()
    arr = []
    for x in (singer, (name + " " + singer).strip(), (singer + " " + name).strip()):
        if x and x not in arr:
            arr.append(x[:40])
    return ",".join(arr[:4])


def probe(query):
    """测试在线点歌全流程，返回每一步结果，供控制台反馈界面展示。"""
    cfg = load_config()
    q = _clean_query(query)
    if not cfg.get("enabled"):
        return {"ok": False, "provider": cfg.get("provider") or "auto", "query": q,
                "error": "在线歌源尚未启用", "steps": [], "elapsed_ms": 0}
    provider = detect_provider(cfg)
    if provider == "free":
        return free_source.probe(q, cfg)
    t0 = time.time()
    entry = resolve_to_library(q)
    elapsed = int((time.time() - t0) * 1000)
    steps = [{"step": "在线搜索与解析", "ok": bool(entry), "source": "觅音" if provider in ("qwex", "miyinmusic") else provider,
              "detail": ("已缓存：" + str(entry.get("title") or "")) if entry else "未找到可播放歌曲，请检查觅音连接/音源/令牌"}]
    if not entry:
        return {"ok": False, "provider": provider, "query": q, "error": steps[-1]["detail"],
                "steps": steps, "elapsed_ms": elapsed}
    return {"ok": True, "provider": provider, "query": q, "entry": entry,
            "steps": steps, "elapsed_ms": elapsed}


def resolve_to_library(query):
    """搜索并解析第一首可播放歌曲，下载转码后加入 HA 歌曲库；失败返回 None。"""
    cfg = load_config()
    if not cfg.get("enabled"):
        return None
    provider = detect_provider(cfg)
    if provider == "free":
        return free_source.resolve_to_library(query, cfg)
    if not cfg.get("base_url"):
        return None
    q = _clean_query(query)
    if not q or music_store._norm(q) in RANDOM_WORDS:
        return None
    if provider == "qwex":
        return _qwex_resolve(cfg, q)
    if not cfg.get("api_key"):
        return None
    deadline = time.time() + RESOLVE_DEADLINE_SEC
    last_err = None
    for platform in _platforms_for(cfg):
        if time.time() >= deadline:
            break
        try:
            qs = urllib.parse.urlencode({"q": q[:100], "platform": platform, "limit": "5"})
            res = _http(cfg, "GET", "/search?" + qs, timeout=min(5.0, max(1.0, deadline - time.time())))
            items = (((res.get("result") or {}).get("list")) or [])
        except Exception as e:
            last_err = e
            continue
        for song in items[:4]:
            if not isinstance(song, dict):
                continue
            dur = _song_duration(song)
            if dur and dur < 15:
                continue
            if time.time() >= deadline:
                break
            try:
                media = _http(cfg, "POST", "/playback", {
                    "song": song,
                    "quality": cfg.get("quality") or "128k",
                    "fallback": bool(cfg.get("fallback", True)),
                }, timeout=min(9.0, max(1.0, deadline - time.time() + 1.5)))
            except Exception as e:
                last_err = e
                continue
            url = media.get("url")
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                last_err = MiYinError("觅音未返回播放直链")
                continue
            try:
                data = _download_source(url, cfg, timeout=min(16.0, max(2.0, deadline - time.time() + 4.0)))
                name = str(song.get("name") or media.get("title") or q).strip() or q
                ext = _detect_ext(data)
                aliases = _song_aliases(song)
                title = music_store._sanitize_title(name) or q[:80]
                entry = music_store.add_song(
                    "miyin_%s%s" % (platform, ext), data, title=title, aliases=aliases,
                    extra={
                        "source": "miyin",
                        "miyin_platform": platform,
                        "miyin_song_name": name[:120],
                        "miyin_singer": str(song.get("singer") or "")[:120],
                        "miyin_quality": str(media.get("quality") or cfg.get("quality") or ""),
                    },
                )
                try:
                    music_store.prune_online(int(cfg.get("cache_max") or 20))
                except Exception:
                    pass
                logger.info("miyin resolve ok: %s (%s/%s) id=%s", title, platform,
                            media.get("quality") or cfg.get("quality"), entry.get("id"))
                return entry
            except Exception as e:
                last_err = e
                continue
    if last_err:
        logger.warning("miyin resolve failed q=%r: %s", q, _redact(str(last_err), cfg))
    return None


def search_candidates(query):
    """控制台收藏夹搜索：使用内置免费源搜索候选，并标注是否已缓存/已收藏。"""
    cfg = load_config()
    info = free_source.search_candidates(query, cfg)
    results = info.get("results") or []
    for c in results:
        existing = music_store.find_matching(c.get("title", ""), c.get("artist", ""))
        if existing:
            c["library_id"] = existing.get("id")
            c["favorite"] = bool(existing.get("favorite"))
    return {"query": info.get("query") or _clean_query(query),
            "provider": "free", "results": results}


def favorite_candidate(candidate):
    cfg = load_config()
    return free_source.favorite_candidate(candidate, cfg)


def import_favorite(query):
    cfg = load_config()
    return free_source.import_favorite(query, cfg)


def fetch_playlist(url):
    return free_source.fetch_playlist(url)
