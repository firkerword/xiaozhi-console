#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HA 侧歌曲库：保存用户上传的歌曲，并转码为设备友好的小体积 MP3。

- 持久化目录：/data/xiaozhi_music（Home Assistant 加载项持久目录；可用环境变量
  XIAOZHI_MUSIC_DIR 覆盖，便于本地测试）
- 上传后的音频统一用 ffmpeg 转为 16kHz 单声道 32kbps MP3，与闹钟 TTS 同规格，
  设备端直接下载到闪存缓存后用原生 music_player 播放，解码/内存压力最小。
- 无 HAOS 用户不依赖本模块：设备端直接播放 /var/upgrade/music/ 下的本地 MP3。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

ROOT = os.environ.get("XIAOZHI_MUSIC_DIR") or os.path.join(
    "/data" if os.path.isdir("/data") else tempfile.gettempdir(),
    "xiaozhi_music",
)
INDEX_PATH = os.path.join(ROOT, "index.json")
LOCK = threading.RLock()
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
AUDIO_EXTS = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".amr")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
RANDOM_WORDS = {
    "random", "any", "随便", "任意", "随机", "来一首", "唱一首", "一首", "一首歌",
    "随便唱", "随便来一首", "任意一首", "你选一首", "你决定", "随机播放",
    "随便唱一首", "随便来首", "随便放一首", "随便播放", "随机来一首",
    "唱首歌", "来首歌", "来一首歌", "唱首", "放首歌",
}


def _ensure_dir():
    os.makedirs(ROOT, exist_ok=True)


def _norm(text):
    s = str(text or "").strip().lower()
    s = re.sub(r"[\s\-_.·,，。!！?？、;；:'\"“”‘’()（）\[\]【】《》<>]+", "", s)
    return s


def _load_unlocked():
    try:
        with open(INDEX_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get("songs") or []
        out = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and ID_RE.match(str(item.get("id", ""))):
                    out.append(item)
        return out
    except Exception:
        return []


def _save_unlocked(songs):
    _ensure_dir()
    tmp = INDEX_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"songs": songs}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, INDEX_PATH)


def _public(song):
    out = {
        "id": song.get("id", ""),
        "title": song.get("title", ""),
        "aliases": song.get("aliases") or [],
        "duration": round(float(song.get("duration") or 0), 1),
        "size": int(song.get("size") or 0),
        "created": int(song.get("created") or 0),
        "path": "/music/file/%s.mp3" % song.get("id", ""),
    }
    if song.get("source"):
        out["source"] = song.get("source")
    singer = song.get("miyin_singer") or song.get("free_singer")
    if singer:
        out["singer"] = singer
    if song.get("favorite"):
        out["favorite"] = True
    return out


def _ordered_songs(songs):
    # 收藏优先，其次按歌名/ID 稳定排序
    return sorted(songs, key=lambda s: (0 if s.get("favorite") else 1,
                                        str(s.get("title", "")), str(s.get("id", ""))))


def list_songs():
    with LOCK:
        songs = _load_unlocked()
        return [_public(s) for s in _ordered_songs(songs)]


def _match_score(song, q):
    if not q:
        return 0
    nq = _norm(q)
    if not nq:
        return 0
    title = str(song.get("title", ""))
    nt = _norm(title)
    if str(song.get("id", "")).lower() == str(q).strip().lower():
        return 100
    if nt == nq:
        return 90
    if nq in nt:
        return 80
    if nt and nt in nq:
        return 70
    for alias in (song.get("aliases") or []):
        na = _norm(alias)
        if not na:
            continue
        if na == nq:
            return 85
        if nq in na or na in nq:
            return 75
    return 0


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


def _fuzzy_match_score(song, q):
    """语音同音错字兜底：例如收藏《慢品人间烟火气》，说成“漫品人间烟火器”也能命中。"""
    nq = _norm(q)
    if len(nq) < 3:
        return 0
    candidates = [str(song.get("title", ""))] + list(song.get("aliases") or [])
    best = 0
    for text in candidates:
        nt = _norm(text)
        if not nt:
            continue
        matched = sum(1 for ch in nq if ch in nt)
        ratio = matched / float(len(nq))
        lcs = _lcs_len(nq, nt)
        need = len(nq) - 2 if len(nq) >= 5 else len(nq) - 1
        if ratio < 0.6:
            continue
        if matched < need and lcs < min(4, len(nq)):
            continue
        score = int(40 + ratio * 30 + lcs * 3)
        if score > best:
            best = score
    return best


def find_matching(title, artist=""):
    nt = _norm(title)
    if not nt:
        return None
    na = _norm(artist)
    with LOCK:
        songs = _load_unlocked()
    matches = [s for s in songs if _norm(s.get("title", "")) == nt]
    if not matches:
        return None
    if na:
        for s in matches:
            if _norm(s.get("free_singer") or s.get("miyin_singer") or "") == na:
                return _public(s)
    return _public(matches[0])


def get_song(song_id):
    sid = str(song_id or "").strip()
    if not ID_RE.match(sid):
        return None
    with LOCK:
        songs = _load_unlocked()
    for s in songs:
        if s.get("id") == sid:
            return _public(s)
    return None


def set_favorite(song_id, favorite=True):
    sid = str(song_id or "").strip()
    if not ID_RE.match(sid):
        return None
    with LOCK:
        songs = _load_unlocked()
        target = None
        for s in songs:
            if s.get("id") == sid:
                target = s
                break
        if target is None:
            return None
        if favorite:
            target["favorite"] = True
            target["favorited_at"] = int(time.time())
        else:
            target.pop("favorite", None)
            target.pop("favorited_at", None)
        _save_unlocked(songs)
        return _public(target)


def _clean_voice_query(q):
    s = str(q or "").strip()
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
    return s or str(q or "").strip()


def resolve_song(query):
    raw_q = str(query or "").strip()
    q = _clean_voice_query(raw_q)
    with LOCK:
        songs = _load_unlocked()
    if not songs:
        return None
    ordered = _ordered_songs(songs)
    favorites = [s for s in ordered if s.get("favorite")]
    if not raw_q or _norm(raw_q) in RANDOM_WORDS or _norm(q) in RANDOM_WORDS:
        # 随机点歌也优先从收藏夹里选，避免每次撞同一首
        pool = favorites or ordered
        return _public(pool[int(time.time() * 1000) % len(pool)])
    if q.isdigit():
        idx = int(q) - 1
        if 0 <= idx < len(ordered):
            return _public(ordered[idx])
    # 1) 收藏夹优先（支持歌名/别名/同音错字）
    best_fav = None
    best_fav_score = 0
    for s in favorites:
        score = _match_score(s, q) or _match_score(s, raw_q)
        if score <= 0:
            score = _fuzzy_match_score(s, q)
        if score > best_fav_score:
            best_fav = s
            best_fav_score = score
    if best_fav is not None and best_fav_score > 0:
        return _public(best_fav)
    # 2) 普通本地歌曲匹配
    best = None
    best_score = 0
    for s in songs:
        score = _match_score(s, q)
        if score > best_score:
            best = s
            best_score = score
    return _public(best) if best else None


def _probe_duration(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8,
        )
        txt = r.stdout.decode("utf-8", "replace").strip().splitlines()
        return float(txt[0]) if txt else 0.0
    except Exception:
        return 0.0


def _sanitize_title(title):
    t = str(title or "").replace("\r", " ").replace("\n", " ").strip()
    t = os.path.basename(t)[:80].strip()
    return t


def add_song(filename, data, title="", aliases="", extra=None):
    if not data:
        raise ValueError("上传文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("文件过大（最大 30MB）")
    base = os.path.basename(str(filename or "").replace("\\", "/"))
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if ext not in AUDIO_EXTS:
        raise ValueError("不支持的音频格式：%s" % (ext or "未知"))
    display_title = _sanitize_title(title) or _sanitize_title(stem)
    if not display_title:
        display_title = "未命名歌曲"
    alias_list = []
    if aliases:
        for part in re.split(r"[,，、;；|]+", str(aliases)):
            a = part.strip()
            if a and a not in alias_list:
                alias_list.append(a[:40])

    with LOCK:
        _ensure_dir()
        songs = _load_unlocked()
        target = None
        for s in songs:
            if _norm(s.get("title", "")) == _norm(display_title):
                target = s
                break
        song_id = target.get("id") if target else uuid.uuid4().hex[:10]
        if not ID_RE.match(str(song_id)):
            song_id = uuid.uuid4().hex[:10]
        out_path = os.path.join(ROOT, "%s.mp3" % song_id)
        tmp_in = os.path.join(ROOT, ".upload_%s%s" % (uuid.uuid4().hex[:8], ext))
        tmp_out = os.path.join(ROOT, ".convert_%s.mp3" % uuid.uuid4().hex[:8])
        converted = False
        try:
            with open(tmp_in, "wb") as f:
                f.write(data)
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                try:
                    r = subprocess.run(
                        [ffmpeg, "-y", "-loglevel", "error", "-i", tmp_in, "-vn",
                         "-ar", "16000", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "32k",
                         "-map_metadata", "-1", tmp_out],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
                    )
                    if r.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 200:
                        os.replace(tmp_out, out_path)
                        converted = True
                    else:
                        err = (r.stderr or b"").decode("utf-8", "replace").strip()
                        if ext != ".mp3":
                            raise ValueError("音频转码失败：%s" % (err[:120] or "ffmpeg error"))
                except ValueError:
                    raise
                except Exception as e:
                    if ext != ".mp3":
                        raise ValueError("音频转码失败：%s" % str(e)[:120])
            if not converted:
                if ext != ".mp3":
                    raise ValueError("服务器缺少 ffmpeg，无法转换该格式；请上传 MP3")
                with open(out_path, "wb") as f:
                    f.write(data)
                converted = True
            size = os.path.getsize(out_path)
            if size <= 0:
                raise ValueError("生成的 MP3 为空")
            duration = _probe_duration(out_path)
            now = int(time.time())
            entry = {
                "id": song_id,
                "title": display_title,
                "aliases": alias_list or (target.get("aliases") if target else []) or [],
                "duration": round(duration, 1),
                "size": size,
                "created": target.get("created") if target else now,
                "updated": now,
                "converted": converted,
                "source_name": base[:120],
            }
            if isinstance(extra, dict):
                entry.update(extra)
            # 重新下载/更新同一首歌时保留原收藏标记，避免在线缓存刷新把收藏弄丢
            if target and target.get("favorite") and not entry.get("favorite"):
                entry["favorite"] = True
                if target.get("favorited_at"):
                    entry["favorited_at"] = target.get("favorited_at")
            if target:
                songs = [s for s in songs if s.get("id") != song_id]
            songs.append(entry)
            _save_unlocked(songs)
            return _public(entry)
        finally:
            for p in (tmp_in, tmp_out):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass


def prune_online(limit=20):
    try:
        limit = max(1, min(100, int(limit)))
    except Exception:
        limit = 20
    drop_ids = []
    with LOCK:
        songs = _load_unlocked()
        online = sorted([s for s in songs
                         if s.get("source") in ("miyin", "free") and not s.get("favorite")],
                        key=lambda s: int(s.get("created") or 0))
        if len(online) > limit:
            cut = set(s.get("id") for s in online[:len(online) - limit])
            drop_ids = [s.get("id") for s in online if s.get("id") in cut]
            kept = [s for s in songs if s.get("id") not in cut]
            _save_unlocked(kept)
    for sid in drop_ids:
        if not sid or not ID_RE.match(str(sid)):
            continue
        try:
            os.remove(os.path.join(ROOT, "%s.mp3" % sid))
        except OSError:
            pass
    return len(drop_ids)


def delete_song(song_id):
    sid = str(song_id or "").strip()
    if not ID_RE.match(sid):
        return False
    with LOCK:
        songs = _load_unlocked()
        kept = [s for s in songs if s.get("id") != sid]
        if len(kept) == len(songs):
            return False
        _save_unlocked(kept)
    try:
        os.remove(os.path.join(ROOT, "%s.mp3" % sid))
    except OSError:
        pass
    return True


def get_song_file(song_id):
    sid = str(song_id or "").strip()
    if sid.lower().endswith(".mp3"):
        sid = sid[:-4]
    if not ID_RE.match(sid):
        return None
    path = os.path.join(ROOT, "%s.mp3" % sid)
    if not os.path.isfile(path):
        return None
    with LOCK:
        songs = _load_unlocked()
        meta = next((s for s in songs if s.get("id") == sid), None)
    return {"id": sid, "title": (meta or {}).get("title", sid), "path": path,
            "size": os.path.getsize(path)}


def list_titles_text(limit=30):
    # list_songs 已按收藏优先排序，设备端 song_list 也会优先展示收藏歌曲
    titles = [s["title"] for s in list_songs() if s.get("title")]
    return "\n".join(titles[:limit])
