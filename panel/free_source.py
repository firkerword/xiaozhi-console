#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内置免费在线歌源（酷我 / 网易云 / 酷狗）。

不依赖外部觅音服务，直接由 HA 服务端搜索公开接口并解析播放直链，
下载后复用 music_store 转码缓存，设备端仍然只下载当前一首 32kbps MP3。
"""
import ast
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import music_store

logger = logging.getLogger("xiaozhi.free_source")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
RESOLVE_DEADLINE_SEC = 6.8
MAX_DOWNLOAD_BYTES = 35 * 1024 * 1024
FREE_PLATFORMS = ("kw", "wy", "kg")
QUALITY_NAMES = {"128k": "标准 128k", "320k": "高品质 320k", "flac": "无损 flac"}


class FreeSourceError(Exception):
    pass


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


def _clean_text(s):
    s = str(s or "")
    s = s.replace("\\u0026", "&").replace("\\&", "&").replace("&nbsp;", " ")
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _http_get(url, headers=None, timeout=6.0, want_json=False, follow=True):
    hdr = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, headers=hdr)
    if not follow:
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        opener = urllib.request.build_opener(NoRedirect)
    else:
        opener = urllib.request.build_opener()
    try:
        with opener.open(req, timeout=max(1.0, timeout)) as resp:
            raw = resp.read()
            status = getattr(resp, "status", 200) or 200
            return status, raw
    except urllib.error.HTTPError as e:
        if want_json:
            raise FreeSourceError("HTTP %d" % e.code)
        raise FreeSourceError("HTTP %d" % e.code)


def _clean_kuwo_obj(obj):
    if isinstance(obj, dict):
        return {k: _clean_kuwo_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_kuwo_obj(v) for v in obj]
    if isinstance(obj, str):
        return obj.replace("\\u0026", "&").replace("\\&", "&").replace("&nbsp;", " ")
    return obj


# ---------------------------------------------------------------------------
# 各平台适配：search(query, limit, timeout) -> list[dict]
#             play_url(song, timeout) -> (url, quality_note)
# ---------------------------------------------------------------------------

def _kuwo_search(query, limit=5, timeout=4.0):
    params = urllib.parse.urlencode({
        "all": query, "ft": "music", "itemset": "web_2013", "client": "kt",
        "pn": "0", "rn": str(limit), "rformat": "json", "encoding": "utf8",
    })
    # https://search.kuwo.cn 返回空结果，社区接口仍以 http 正常返回字面量 dict
    status, raw = _http_get("http://search.kuwo.cn/r.s?" + params,
                            {"Referer": "https://www.kuwo.cn/"}, timeout=timeout)
    text = raw.decode("utf-8", "replace")
    try:
        data = ast.literal_eval(text)
    except Exception:
        try:
            data = json.loads(text)
        except Exception as e:
            raise FreeSourceError("酷我搜索返回格式异常：%s" % e)
    data = _clean_kuwo_obj(data)
    items = (data or {}).get("abslist") or []
    out = []
    for item in items:
        rid = str(item.get("MUSICRID") or item.get("musicrid") or "")
        rid = rid.replace("MUSIC_", "").strip()
        title = _clean_text(item.get("NAME") or item.get("SONGTITLE") or item.get("SONGNAME") or "")
        if not rid or not title:
            continue
        try:
            dur = int(item.get("DURATION") or 0)
        except Exception:
            dur = 0
        out.append({
            "source": "kw", "source_name": "酷我音乐", "song_id": rid,
            "title": title, "artist": _clean_text(item.get("ARTIST") or "未知歌手"),
            "album": _clean_text(item.get("ALBUM") or ""), "duration": dur,
        })
    return out


def _kuwo_play(song, timeout=5.0):
    rid = str(song.get("song_id") or "")
    url = ""
    for fmt in ("mp3", "aac"):
        qs = urllib.parse.urlencode({"type": "convert_url3", "rid": rid, "format": fmt, "response": "url"})
        status, raw = _http_get("https://antiserver.kuwo.cn/anti.s?" + qs,
                                {"Referer": "https://www.kuwo.cn/"}, timeout=timeout)
        text = raw.decode("utf-8", "replace").strip()
        if text.startswith("{"):
            try:
                url = str(json.loads(text).get("url") or "").strip()
            except Exception:
                url = ""
        else:
            url = text
        if url.lower() in ("null", "none", "error"):
            url = ""
        if url:
            return url, ("128k" if fmt == "mp3" else "aac")
    raise FreeSourceError("酷我未返回播放地址（可能为付费歌曲）")


def _netease_search(query, limit=5, timeout=4.0):
    params = urllib.parse.urlencode({
        "csrf_token": "", "s": query, "type": "1", "offset": "0", "limit": str(limit),
    })
    status, raw = _http_get("https://music.163.com/api/search/get/web?" + params,
                            {"Referer": "https://music.163.com/", "Accept": "application/json"},
                            timeout=timeout, want_json=True)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise FreeSourceError("网易云搜索返回异常：%s" % e)
    if data.get("code") not in (200, None):
        raise FreeSourceError("网易云搜索返回 code=%s" % data.get("code"))
    out = []
    for item in ((data.get("result") or {}).get("songs") or [])[:limit]:
        sid = str(item.get("id") or "")
        title = _clean_text(item.get("name") or "")
        if not sid or not title:
            continue
        artists = item.get("artists") or item.get("ar") or []
        artist = " / ".join(_clean_text(a.get("name") or "") for a in artists
                            if isinstance(a, dict) and a.get("name")) or "未知歌手"
        album = item.get("album") or {}
        try:
            dur = int(item.get("duration") or 0) // 1000
        except Exception:
            dur = 0
        out.append({
            "source": "wy", "source_name": "网易云音乐", "song_id": sid,
            "title": title, "artist": artist,
            "album": _clean_text(album.get("name") or "") if isinstance(album, dict) else "",
            "duration": dur,
        })
    return out


def _netease_play(song, timeout=5.0):
    sid = str(song.get("song_id") or "")
    outer = "https://music.163.com/song/media/outer/url?id=%s.mp3" % urllib.parse.quote(sid)
    headers = {"Referer": "https://music.163.com/"}
    try:
        status, raw = _http_get(outer, headers, timeout=timeout, follow=False)
        if status == 200 and raw:
            # 200 表示直接返回音频流（少见）
            return outer, "128k"
    except FreeSourceError:
        # 带 Location 的 3xx 在 urllib 中会走 HTTPError
        pass
    # 手动解析 302 Location
    req = urllib.request.Request(outer, headers={"User-Agent": UA, "Referer": "https://music.163.com/"})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=max(1.0, timeout)) as resp:
            loc = resp.headers.get("Location") or resp.headers.get("location")
            if loc:
                return loc, "128k"
            return outer, "128k"
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") or e.headers.get("location")
        if loc:
            if "music.126.net" in loc or "/song/media/outer" not in loc:
                return loc, "128k"
            return loc, "128k"
        raise FreeSourceError("网易云该歌曲不可用（可能为 VIP/下架）")


def _kugou_search(query, limit=5, timeout=4.0):
    params = urllib.parse.urlencode({
        "keyword": query, "page": "1", "pagesize": str(limit), "userid": "-1",
        "clientver": "2000", "platform": "WebFilter", "tag": "em", "filter": "2",
        "iscorrection": "1", "privilege_filter": "0",
    })
    status, raw = _http_get("https://songsearch.kugou.com/song_search_v2?" + params,
                            {"Referer": "https://www.kugou.com/"}, timeout=timeout, want_json=True)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise FreeSourceError("酷狗搜索返回异常：%s" % e)
    out = []
    for item in (((data or {}).get("data") or {}).get("lists") or [])[:limit]:
        fhash = str(item.get("FileHash") or "")
        title = _clean_text(item.get("SongName") or "")
        if not fhash or not title:
            continue
        try:
            dur = int(item.get("Duration") or 0)
        except Exception:
            dur = 0
        out.append({
            "source": "kg", "source_name": "酷狗音乐", "song_id": fhash,
            "title": title, "artist": _clean_text(item.get("SingerName") or "未知歌手"),
            "album": _clean_text(item.get("AlbumName") or ""), "duration": dur,
        })
    return out


def _kugou_play(song, timeout=5.0):
    qs = urllib.parse.urlencode({"cmd": "playInfo", "hash": song.get("song_id") or ""})
    status, raw = _http_get("https://m.kugou.com/app/i/getSongInfo.php?" + qs,
                            {"Referer": "https://www.kugou.com/"}, timeout=timeout, want_json=True)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise FreeSourceError("酷狗解析返回异常：%s" % e)
    url = str((data or {}).get("url") or "").strip()
    if not url:
        raise FreeSourceError("酷狗该歌曲不可用（可能为付费歌曲）")
    return url, "128k"


SOURCE_FUNCS = {
    "kw": (_kuwo_search, _kuwo_play),
    "wy": (_netease_search, _netease_play),
    "kg": (_kugou_search, _kugou_play),
}


def _platforms_for(cfg):
    p = str(cfg.get("platform") or "auto").lower()
    if p in FREE_PLATFORMS:
        order = [p] + [x for x in ("kw", "wy", "kg") if x != p]
        return order
    return ["kw", "wy", "kg"]


def _normalize(s):
    s = str(s or "").lower()
    return re.sub(r"[\s\-_/·,，.。!！?？'\"()（）\[\]【】]+", "", s)


BAD_WORDS = ("伴奏", "ktv", "dj", "翻唱", "cover", "纯音乐", "remix", "live", "现场",
             "铃声", "试听", "片段", "原唱", "钢琴", "吉他", "女声", "男声", "演奏",
             "交响", "串烧", "演唱会", "演唱会版", "广场舞", "慢摇")


def _rank_candidates(query, songs):
    qn = _normalize(query)
    tokens = [t for t in re.split(r"\s+", query.strip()) if t]
    scored = []
    for idx, song in enumerate(songs):
        title = str(song.get("title") or "")
        artist = str(song.get("artist") or "")
        title_low = title.lower()
        query_low = query.lower()
        tn = _normalize(title)
        an = _normalize(artist)
        # 网易云/酷我常把周杰伦简写成 Jay
        an_alias = an.replace("jay", "周杰伦") if "周杰伦" in query else an
        score = 0.0
        title_hits = 0
        artist_hits = 0
        for tok in tokens:
            t = _normalize(tok)
            if not t:
                continue
            if t in tn:
                title_hits += 1
            if t in an or t in an_alias:
                artist_hits += 1
        score += title_hits * 38
        score += artist_hits * 30
        if qn and qn == tn:
            score += 70
        elif qn and (qn in tn or tn in qn):
            score += 35
        # 搜索词里的歌名/歌手在标题里完全没命中，不能因为歌手命中就选成别的歌
        if tokens and title_hits == 0:
            score -= 65
        for bad in BAD_WORDS:
            if bad in title_low and bad not in query_low:
                score -= 95
        if title.count("+") >= 1 or title.count("+") >= 2:
            if "+" not in query:
                score -= 45
        if len(title) > 26 and len(query) <= 12:
            score -= 25
        dur = song.get("duration") or 0
        try:
            dur = float(dur)
        except Exception:
            dur = 0
        if dur and dur < 45:
            score -= 40
        elif dur and dur < 120 and "片段" not in query:
            score -= 15
        if dur and dur > 120:
            score += 6
        score -= idx * 0.2
        scored.append((score, idx, song))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [x[2] for x in scored if x[0] >= 18]


def _lcs_len(a, b):
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def _rank_candidates_relaxed(query, songs):
    """语音识别同音错字兜底：如“漫品人间烟火器”仍能匹配“慢品人间烟火气”。"""
    qn = _normalize(query)
    if len(qn) < 3:
        return []
    qlow = query.lower()
    scored = []
    for idx, song in enumerate(songs):
        title = str(song.get("title") or "")
        title_low = title.lower()
        tn = _normalize(title)
        if not tn:
            continue
        if any(bad in title_low and bad not in qlow for bad in BAD_WORDS):
            continue
        if "+" in title and "+" not in query:
            continue
        matched = sum(1 for ch in qn if ch in tn)
        ratio = matched / float(len(qn))
        lcs = _lcs_len(qn, tn)
        need = len(qn) - 2 if len(qn) >= 5 else len(qn) - 1
        if ratio < 0.6:
            continue
        if matched < need and lcs < min(4, len(qn)):
            continue
        score = ratio * 100 + lcs * 12
        if qn in tn:
            score += 30
        dur = song.get("duration") or 0
        try:
            dur = float(dur)
        except Exception:
            dur = 0
        if dur and dur < 45:
            continue
        if dur and dur < 120 and "片段" not in query:
            score -= 10
        elif dur and dur > 120:
            score += 5
        if len(title) > 26 and len(query) <= 12:
            score -= 15
        score -= idx * 0.5
        scored.append((score, idx, song))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [x[2] for x in scored[:4]]


def _detect_ext(data):
    head = data[:16] if isinstance(data, (bytes, bytearray)) else b""
    if head.startswith(b"fLaC"):
        return ".flac"
    if head.startswith(b"OggS"):
        return ".ogg"
    if head.startswith(b"RIFF"):
        return ".wav"
    if head.startswith(b"ftyp"):
        return ".m4a"
    return ".mp3"


def _download_source(url, timeout=15.0):
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise FreeSourceError("音源直链无效")
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "*/*", "Referer": "https://music.163.com/",
    })
    try:
        with urllib.request.urlopen(req, timeout=max(2.0, timeout)) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                raise FreeSourceError("音源返回的不是音频内容（%s）" % ctype[:40])
            clen = resp.headers.get("Content-Length")
            if clen and clen.isdigit() and int(clen) > MAX_DOWNLOAD_BYTES:
                raise FreeSourceError("音源文件过大")
            buf = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_DOWNLOAD_BYTES:
                    raise FreeSourceError("音源文件超过大小限制")
    except FreeSourceError:
        raise
    except urllib.error.HTTPError as e:
        raise FreeSourceError("下载音源失败：HTTP %d" % e.code)
    except Exception as e:
        raise FreeSourceError("下载音源失败：%s" % e)
    if len(buf) < 200:
        raise FreeSourceError("音源文件为空")
    return bytes(buf)


def test_connection(cfg=None):
    cfg = cfg or {}
    status = {}
    ok_count = 0
    for src in FREE_PLATFORMS:
        name = SOURCE_FUNCS[src][0].__name__.split("_")[0]
        label = {"kw": "酷我", "wy": "网易云", "kg": "酷狗"}[src]
        try:
            songs = SOURCE_FUNCS[src][0]("晴天", limit=1, timeout=4.0)
            if songs:
                status[src] = {"ok": True, "name": label}
                ok_count += 1
            else:
                status[src] = {"ok": False, "name": label, "error": "无搜索结果"}
        except Exception as e:
            status[src] = {"ok": False, "name": label, "error": str(e)[:80]}
    failed = [v["name"] for v in status.values() if not v.get("ok")]
    warning = ""
    if ok_count == 0:
        raise FreeSourceError("内置免费源全部不可用：" + "；".join(
            "%s %s" % (v["name"], v.get("error", "")) for v in status.values()))
    if failed:
        warning = "部分音源不可用：" + "、".join(failed)
    return {
        "ok": True,
        "provider": "free",
        "base_url": "",
        "username": "内置",
        "role": "free",
        "permissions": ["search", "playback"],
        "platforms": [s for s, v in status.items() if v.get("ok")],
        "qualities": ["128k"],
        "sources": ok_count,
        "source_status": status,
        "warning": warning,
        "media_url_mode": "direct",
    }


SRC_LABELS = {"kw": "酷我", "wy": "网易云", "kg": "酷狗"}


def _trace_add(trace, step, ok, source="", detail=""):
    if trace is not None:
        trace.append({"step": step, "ok": bool(ok), "source": source, "detail": str(detail or "")[:160]})


def _resolve(query, cfg=None, trace=None, deadline_sec=None):
    cfg = cfg or {}
    q = _clean_query(query)
    if not q or music_store._norm(q) in getattr(music_store, "RANDOM_WORDS", set()):
        _trace_add(trace, "整理歌名", False, "", "歌名为空或不是可搜索歌曲")
        return None
    deadline = time.time() + (deadline_sec or RESOLVE_DEADLINE_SEC)
    last_err = None
    variants = [q]
    if "的" in q:
        alt = re.sub(r"的+", " ", q).strip()
        if alt and alt not in variants:
            variants.append(alt)
    for src in _platforms_for(cfg):
        if time.time() >= deadline:
            _trace_add(trace, "搜索", False, SRC_LABELS.get(src, src), "总耗时预算已用完")
            break
        label = SRC_LABELS.get(src, src)
        search_fn, play_fn = SOURCE_FUNCS[src]
        ranked = []
        search_err = ""
        t_search = time.time()
        for sq in variants:
            if time.time() >= deadline:
                break
            try:
                songs = search_fn(sq, limit=5, timeout=min(4.0, max(1.0, deadline - time.time())))
            except Exception as e:
                search_err = str(e)
                last_err = e
                continue
            ranked = _rank_candidates(sq, songs)
            if not ranked and songs:
                ranked = _rank_candidates_relaxed(sq, songs)
            if ranked:
                break
            if songs:
                search_err = "找到 %d 条但都相关性低/像是伴奏翻唱" % len(songs)
        if not ranked:
            _trace_add(trace, "搜索", False, label,
                       search_err or "没有找到匹配的歌曲")
            continue
        _trace_add(trace, "搜索", True, label,
                   "命中 %d 首，首选：%s - %s" % (
                       len(ranked), ranked[0].get("title", ""), ranked[0].get("artist", "")))
        for song in ranked[:4]:  # 已过滤低相关/伴奏/DJ 版本
            if time.time() >= deadline:
                _trace_add(trace, "解析直链", False, label, "总耗时预算已用完")
                break
            name = "%s - %s" % (song.get("title", ""), song.get("artist", ""))
            try:
                url, quality = play_fn(song, timeout=min(5.0, max(1.0, deadline - time.time() + 0.5)))
            except Exception as e:
                last_err = e
                _trace_add(trace, "解析直链", False, label, "%s（%s）" % (name, e))
                continue
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                last_err = FreeSourceError("音源未返回播放直链")
                _trace_add(trace, "解析直链", False, label, "%s（未返回直链）" % name)
                continue
            _trace_add(trace, "解析直链", True, label, "%s（%s）" % (name, quality))
            try:
                t_dl = time.time()
                data = _download_source(url, timeout=min(15.0, max(2.0, deadline - time.time() + 3.5)))
                _trace_add(trace, "下载音频", True, label,
                           "%.2f MB，用时 %.1fs" % (len(data) / 1048576.0, time.time() - t_dl))
            except Exception as e:
                last_err = e
                _trace_add(trace, "下载音频", False, label, "%s（%s）" % (name, e))
                continue
            try:
                title = music_store._sanitize_title(str(song.get("title") or q)) or q[:80]
                artist = str(song.get("artist") or "")
                aliases_list = []
                for x in (artist, (title + " " + artist).strip(), (artist + " " + title).strip()):
                    if x and x not in aliases_list:
                        aliases_list.append(x[:40])
                entry = music_store.add_song(
                    "free_%s%s" % (src, _detect_ext(data)), data,
                    title=title, aliases=",".join(aliases_list[:4]),
                    extra={
                        "source": "free",
                        "free_source": src,
                        "free_song_name": title[:120],
                        "free_singer": artist[:120],
                        "free_quality": str(quality or "128k"),
                    },
                )
                try:
                    music_store.prune_online(int(cfg.get("cache_max") or 20))
                except Exception:
                    pass
                _trace_add(trace, "写入缓存", True, src, "已转码缓存：%s（id=%s）" % (
                    title, entry.get("id") if isinstance(entry, dict) else ""))
                logger.info("free source resolve ok: %s - %s (%s/%s) id=%s",
                            title, artist, src, quality,
                            entry.get("id") if isinstance(entry, dict) else "")
                return entry
            except Exception as e:
                last_err = e
                _trace_add(trace, "写入缓存", False, label, str(e))
                continue
    if last_err:
        logger.warning("free source resolve failed q=%r: %s", q, last_err)
    return None


def resolve_to_library(query, cfg=None):
    return _resolve(query, cfg, None)


def search_candidates(query, cfg=None, limit=8):
    """在线搜索歌曲候选列表（不下载），供 HA 控制台收藏夹使用。"""
    cfg = cfg or {}
    q = _clean_query(query)
    if not q:
        return {"query": "", "results": []}
    deadline = time.time() + 8.0
    variants = [q]
    if "的" in q:
        alt = re.sub(r"的+", " ", q).strip()
        if alt and alt not in variants:
            variants.append(alt)
    results = []
    seen = set()
    for src in _platforms_for(cfg):
        if time.time() >= deadline or len(results) >= limit:
            break
        label = SRC_LABELS.get(src, src)
        search_fn = SOURCE_FUNCS[src][0]
        ranked = []
        for sq in variants:
            if time.time() >= deadline:
                break
            try:
                songs = search_fn(sq, limit=8, timeout=min(3.5, max(1.0, deadline - time.time())))
            except Exception as e:
                logger.info("free search %s failed q=%r: %s", src, q, e)
                continue
            ranked = _rank_candidates(sq, songs)
            if not ranked and songs:
                ranked = _rank_candidates_relaxed(sq, songs)
            if ranked:
                break
        for s in ranked[:6]:
            title = str(s.get("title") or "").strip()
            artist = str(s.get("artist") or "").strip()
            if not title:
                continue
            key = (_normalize(title), _normalize(artist))
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "source": src,
                "source_name": label,
                "song_id": str(s.get("song_id") or ""),
                "title": title,
                "artist": artist or "未知歌手",
                "album": str(s.get("album") or ""),
                "duration": s.get("duration") or 0,
            })
            if len(results) >= limit:
                break
    return {"query": q, "results": results}


def _playlist_json(url, headers=None, timeout=12.0):
    status, raw = _http_get(url, headers, timeout=timeout, want_json=True)
    return json.loads(raw.decode("utf-8", "replace"))


def _playlist_track(title, artist, duration=0):
    title = _clean_text(title).strip()
    artist = _clean_text(artist).strip()
    if not title:
        return None
    query = ("%s - %s" % (title, artist)).strip(" -") if artist else title
    return {"title": title, "artist": artist, "duration": int(duration or 0), "query": query}


def _fetch_netease_playlist(url):
    m = re.search(r"[?&]id=(\d+)", url) or re.search(r"/playlist/(\d+)", url)
    if not m:
        raise ValueError("网易云歌单链接里没有找到歌单 ID")
    pid = m.group(1)
    headers = {"Referer": "https://music.163.com/", "Accept": "application/json"}
    data = _playlist_json("https://music.163.com/api/v6/playlist/detail?id=%s&n=1000" % pid,
                          headers=headers, timeout=12.0)
    pl = data.get("playlist") if isinstance(data, dict) else None
    if not isinstance(pl, dict):
        raise FreeSourceError("网易云歌单读取失败（可能已删除或需要登录）")
    name = _clean_text(pl.get("name") or "").strip() or ("网易云歌单 %s" % pid)
    ids = []
    for x in (pl.get("trackIds") or []):
        if isinstance(x, dict) and x.get("id") is not None:
            sid = str(x.get("id"))
            if sid and sid not in ids:
                ids.append(sid)
    # 旧接口兜底：部分歌单只返回 tracks
    fallback = {}
    for s in (pl.get("tracks") or []):
        if not isinstance(s, dict):
            continue
        ar = s.get("ar") or s.get("artists") or []
        artist = " / ".join(_clean_text(a.get("name") or "") for a in ar
                            if isinstance(a, dict) and a.get("name"))
        sid = str(s.get("id") or "")
        if sid:
            fallback[sid] = {
                "title": s.get("name") or "",
                "artist": artist,
                "duration": int(s.get("dt") or s.get("duration") or 0) // 1000,
            }
    if not ids:
        ids = list(fallback.keys())
    smap = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        try:
            d = _playlist_json("https://music.163.com/api/song/detail?ids=" +
                               urllib.parse.quote("[" + ",".join(chunk) + "]"),
                               headers=headers, timeout=12.0)
        except Exception as e:
            logger.info("netease playlist song batch failed: %s", e)
            continue
        for s in (d.get("songs") or []):
            if not isinstance(s, dict):
                continue
            ar = s.get("ar") or s.get("artists") or []
            artist = " / ".join(_clean_text(a.get("name") or "") for a in ar
                                if isinstance(a, dict) and a.get("name"))
            sid = str(s.get("id") or "")
            if sid:
                smap[sid] = {
                    "title": s.get("name") or "",
                    "artist": artist,
                    "duration": int(s.get("dt") or s.get("duration") or 0) // 1000,
                }
    tracks = []
    for sid in ids:
        item = smap.get(sid) or fallback.get(sid)
        if not item:
            continue
        t = _playlist_track(item.get("title"), item.get("artist"), item.get("duration") or 0)
        if t:
            tracks.append(t)
    if not tracks:
        raise FreeSourceError("网易云歌单里没有可读取的歌曲")
    return {"platform": "netease", "name": name, "track_count": len(tracks), "tracks": tracks}


def _fetch_kuwo_playlist(url):
    m = re.search(r"playlist_detail/(\d+)", url) or re.search(r"[?&](?:pid|id)=(\d+)", url)
    if not m:
        raise ValueError("酷我歌单链接里没有找到歌单 ID")
    pid = m.group(1)
    api = ("http://nplserver.kuwo.cn/pl.svc?op=getlistinfo&pid=%s&pn=0&rn=500"
           "&encode=utf8&keyset=pl2012&identity=kuwo&pcmp4=1"
           "&vipver=MUSIC_9.0.1.0_W1&newver=1" % pid)
    data = _playlist_json(api, headers={"Referer": "https://www.kuwo.cn/", "User-Agent": UA}, timeout=12.0)
    if not isinstance(data, dict):
        raise FreeSourceError("酷我歌单读取失败")
    raw_list = data.get("musiclist") or []
    name = _clean_text(data.get("info") or data.get("name") or data.get("title") or "").strip() or ("酷我歌单 %s" % pid)
    tracks = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        t = _playlist_track(item.get("name") or item.get("displayname") or "",
                            item.get("artist") or "",
                            item.get("duration") or 0)
        if t:
            tracks.append(t)
        if len(tracks) >= 500:
            break
    if not tracks:
        raise FreeSourceError("酷我歌单里没有可读取的歌曲")
    return {"platform": "kuwo", "name": name, "track_count": len(tracks), "tracks": tracks}


def fetch_playlist(url):
    """解析酷我 / 网易云歌单分享链接，返回曲目列表（不自动收藏，供控制台确认导入）。"""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        raise ValueError("请输入完整的歌单链接")
    host = (urllib.parse.urlparse(u).hostname or "").lower()
    if "music.163.com" in host or "163cn.tv" in host:
        return _fetch_netease_playlist(u)
    if "kuwo.cn" in host:
        return _fetch_kuwo_playlist(u)
    raise ValueError("暂不支持该链接，目前支持酷我、网易云歌单分享链接")


def favorite_candidate(candidate, cfg=None):
    """把用户选中的在线搜索结果下载转码并加入歌曲库，同时标记为收藏。"""
    if not isinstance(candidate, dict):
        raise ValueError("缺少歌曲信息")
    src = str(candidate.get("source") or "").strip().lower()
    if src not in SOURCE_FUNCS:
        raise ValueError("不支持的在线音源")
    title = music_store._sanitize_title(str(candidate.get("title") or ""))
    artist = str(candidate.get("artist") or "").strip()
    if not title:
        raise ValueError("缺少歌名")
    existing = music_store.find_matching(title, artist)
    if existing and music_store.get_song_file(existing.get("id")):
        return music_store.set_favorite(existing.get("id"), True)
    song = {
        "source": src,
        "song_id": str(candidate.get("song_id") or "").strip(),
        "title": title,
        "artist": artist or "未知歌手",
        "album": str(candidate.get("album") or ""),
        "duration": candidate.get("duration") or 0,
    }
    if not song["song_id"]:
        raise ValueError("缺少音源歌曲 ID")
    play_fn = SOURCE_FUNCS[src][1]
    url, quality = play_fn(song, timeout=8.0)
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise FreeSourceError("音源未返回播放直链")
    data = _download_source(url, timeout=20.0)
    aliases_list = []
    for x in (artist, (title + " " + artist).strip(), (artist + " " + title).strip()):
        if x and x not in aliases_list:
            aliases_list.append(x[:40])
    entry = music_store.add_song(
        "free_%s%s" % (src, _detect_ext(data)), data,
        title=title, aliases=",".join(aliases_list[:4]),
        extra={
            "source": "free",
            "free_source": src,
            "free_song_name": title[:120],
            "free_singer": artist[:120],
            "free_quality": str(quality or "128k"),
            "favorite": True,
            "favorited_at": int(time.time()),
        },
    )
    return entry


def import_favorite(query, cfg=None):
    """导入歌单中的单行（歌名 或 歌名 - 歌手）：搜索最佳匹配并加入收藏。"""
    cfg = cfg or {}
    q = _clean_query(query)
    if not q:
        raise ValueError("歌单行内容为空")
    # 先看是否已收藏（支持“歌名 - 歌手”或别名）
    clean_tokens = [x.strip() for x in re.split(r"\s*[-–—]\s*", q) if x.strip()]
    if clean_tokens:
        for t in clean_tokens:
            existing = music_store.find_matching(t)
            if existing and existing.get("favorite"):
                return {"song": existing, "already": True}
    info = search_candidates(q, cfg, limit=8)
    results = info.get("results") or []
    if not results:
        raise FreeSourceError("没有找到匹配的歌曲")
    ranked = _rank_candidates(q, results)
    if not ranked:
        ranked = _rank_candidates_relaxed(q, results)
    if not ranked:
        raise FreeSourceError("没有找到相关性足够高的歌曲")
    last_err = None
    for c in ranked[:3]:
        title = str(c.get("title") or "").strip()
        artist = str(c.get("artist") or "").strip()
        existing = music_store.find_matching(title, artist)
        if existing and existing.get("favorite"):
            return {"song": existing, "already": True}
        try:
            entry = favorite_candidate(c, cfg)
            if entry:
                return {"song": entry, "already": False}
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise FreeSourceError("解析或下载失败：%s" % str(last_err)[:120])
    raise FreeSourceError("收藏失败")


def probe(query, cfg=None):
    trace = []
    t0 = time.time()
    entry = _resolve(query, cfg, trace, deadline_sec=12.0)
    elapsed = int((time.time() - t0) * 1000)
    if not entry:
        err = "没有找到可播放的歌曲"
        for item in reversed(trace):
            if not item.get("ok") and item.get("detail"):
                err = item["detail"]
                break
        return {
            "ok": False,
            "provider": "free",
            "query": _clean_query(query),
            "error": err,
            "steps": trace,
            "elapsed_ms": elapsed,
        }
    return {
        "ok": True,
        "provider": "free",
        "query": _clean_query(query),
        "entry": entry,
        "steps": trace,
        "elapsed_ms": elapsed,
    }
