from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
import yt_dlp
from bs4 import BeautifulSoup
from flask import Flask, jsonify, request, send_file


app = Flask(__name__)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "cache.db"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def normalize_username(value: str) -> str:
    value = (value or "").strip()
    match = re.search(r"tiktok\.com/@([A-Za-z0-9._]+)", value)
    if match:
        return match.group(1)
    return re.sub(r"[^A-Za-z0-9._]", "", value.lstrip("@")).lower()


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS profiles "
            "(username TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at REAL NOT NULL)"
        )


init_db()


def get_cached_profile(username: str, max_age: int = 900) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as db:
        row = db.execute(
            "SELECT payload, updated_at FROM profiles WHERE username=?",
            (username.lower(),),
        ).fetchone()
    if not row or time.time() - row[1] > max_age:
        return None
    try:
        return json.loads(row[0])
    except Exception:
        return None


def cache_profile(username: str, payload: dict[str, Any]) -> None:
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            "INSERT OR REPLACE INTO profiles(username,payload,updated_at) VALUES(?,?,?)",
            (username.lower(), json.dumps(payload), time.time()),
        )


def extract_profile(html: str, username: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    profile: dict[str, Any] = {
        "username": username,
        "nickname": username,
        "avatar": "",
        "bio": "",
        "verified": False,
        "followers": None,
        "following": None,
        "likes": None,
        "videos": None,
    }
    items: list[dict[str, Any]] = []
    sec_uid = ""

    match = re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">(.*?)</script>',
        html,
        re.S,
    )
    if match:
        try:
            scope = json.loads(match.group(1)).get("__DEFAULT_SCOPE__", {})
            detail = scope.get("webapp.user-detail") or {}
            info = detail.get("userInfo") or {}
            user = info.get("user") or {}
            stats = info.get("stats") or {}
            profile.update(
                {
                    "username": user.get("uniqueId") or username,
                    "nickname": user.get("nickname") or username,
                    "avatar": user.get("avatarLarger") or user.get("avatarMedium") or "",
                    "bio": user.get("signature") or "",
                    "verified": bool(user.get("verified")),
                    "followers": stats.get("followerCount"),
                    "following": stats.get("followingCount"),
                    "likes": stats.get("heartCount"),
                    "videos": stats.get("videoCount"),
                }
            )
            sec_uid = user.get("secUid") or ""
        except Exception:
            pass

    if not sec_uid:
        match = re.search(r'"secUid":"([A-Za-z0-9_-]+)"', html)
        if match:
            sec_uid = match.group(1)

    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    for anchor in soup.select('a[href*="/video/"], a[href*="/photo/"]'):
        href = anchor.get("href") or ""
        if href.startswith("/"):
            href = "https://www.tiktok.com" + href
        media_match = re.search(r"/(video|photo)/(\d+)", href)
        if not media_match:
            continue
        media_type, media_id = media_match.groups()
        if media_id in seen:
            continue
        seen.add(media_id)
        image = anchor.find("img")
        poster = ""
        if image:
            poster = image.get("src") or image.get("data-src") or ""
        items.append(
            {
                "id": media_id,
                "type": "image" if media_type == "photo" else "video",
                "url": href,
                "poster": poster,
                "title": (image.get("alt") if image and image.get("alt") else (
                    "Foto" if media_type == "photo" else "Video"
                )),
            }
        )

    return profile, items, sec_uid


def fetch_profile(username: str) -> dict[str, Any]:
    session = requests.Session()
    headers = {
        "User-Agent": UA,
        "Accept-Language": "es-ES,es;q=0.9",
        "Referer": "https://www.tiktok.com/",
    }
    profile_url = f"https://www.tiktok.com/@{quote(username)}"

    profile: dict[str, Any] = {
        "username": username,
        "nickname": username,
        "avatar": "",
        "bio": "",
        "verified": False,
        "followers": None,
        "following": None,
        "likes": None,
        "videos": None,
    }
    items: list[dict[str, Any]] = []
    sec_uid = ""
    errors: list[str] = []

    try:
        oembed_url = (
            "https://www.tiktok.com/oembed?"
            + requests.compat.urlencode({"url": f"https://www.tiktok.com/@{quote(username)}"})
        )
        response = session.get(oembed_url, headers=headers, timeout=8)
        if response.status_code == 200:
            data = response.json()
            profile.update(
                {
                    "nickname": data.get("author_name") or profile["nickname"],
                    "avatar": data.get("thumbnail_url") or profile["avatar"],
                }
            )
    except Exception:
        pass

    try:
        response = session.get(profile_url, headers=headers, timeout=20)
        if response.status_code == 200:
            profile, dom_items, sec_uid = extract_profile(response.text, username)
            items.extend(dom_items)
        else:
            errors.append(f"HTML HTTP {response.status_code}")
    except Exception as exc:
        errors.append(f"HTML: {exc}")

    if sec_uid:
        try:
            detail = session.get(
                "https://www.tiktok.com/api/user/detail/",
                params={"aid": "1988", "secUid": sec_uid},
                headers=headers,
                timeout=12,
            )
            if detail.status_code == 200:
                user_info = (detail.json() or {}).get("userInfo") or {}
                api_user = user_info.get("user") or {}
                api_stats = user_info.get("stats") or {}
                profile.update(
                    {
                        "username": api_user.get("uniqueId") or profile["username"],
                        "nickname": api_user.get("nickname") or profile["nickname"],
                        "avatar": api_user.get("avatarLarger")
                        or api_user.get("avatarMedium")
                        or profile["avatar"],
                        "bio": api_user.get("signature") or profile["bio"],
                        "verified": bool(api_user.get("verified")),
                        "followers": api_stats.get("followerCount"),
                        "following": api_stats.get("followingCount"),
                        "likes": api_stats.get("heartCount"),
                        "videos": api_stats.get("videoCount"),
                    }
                )
        except Exception as exc:
            errors.append(f"user detail: {exc}")

        cursor = 0
        pages = 0
        while cursor is not None and pages < 100:
            pages += 1
            try:
                response = session.get(
                    "https://www.tiktok.com/api/post/item_list/",
                    params={
                        "aid": "1988",
                        "count": 35,
                        "cursor": cursor,
                        "secUid": sec_uid,
                    },
                    headers=headers,
                    timeout=15,
                )
                if response.status_code != 200:
                    break
                payload = response.json()
                api_items = payload.get("itemList") or []
                for api_item in api_items:
                    media_id = str(api_item.get("id") or "")
                    if not media_id:
                        continue
                    author = (api_item.get("author") or {}).get("uniqueId") or username
                    image_post = api_item.get("imagePost") or {}
                    images = image_post.get("images") or []
                    if images:
                        for index, image in enumerate(images, start=1):
                            image_url = ""
                            url_list = ((image.get("imageURL") or {}).get("urlList") or [])
                            if url_list:
                                image_url = url_list[0]
                            items.append(
                                {
                                    "id": f"{media_id}_{index}",
                                    "type": "image",
                                    "url": f"https://www.tiktok.com/@{author}/photo/{media_id}",
                                    "poster": image_url,
                                    "title": (api_item.get("desc") or "").strip()
                                    or f"Foto {index}/{len(images)}",
                                }
                            )
                    else:
                        video = api_item.get("video") or {}
                        poster = (
                            video.get("cover")
                            or video.get("originCover")
                            or video.get("dynamicCover")
                            or ""
                        )
                        items.append(
                            {
                                "id": media_id,
                                "type": "video",
                                "url": f"https://www.tiktok.com/@{author}/video/{media_id}",
                                "poster": poster,
                                "title": (api_item.get("desc") or "").strip() or "Video",
                            }
                        )
                if not payload.get("hasMore"):
                    break
                cursor = payload.get("cursor")
                if cursor in (None, 0, ""):
                    break
                if cursor == str(cursor):
                    cursor = int(cursor) if str(cursor).isdigit() else None
            except Exception as exc:
                errors.append(f"item list: {exc}")
                break

    # yt-dlp uses TikTok's public profile playlist and is the most reliable
    # way to enumerate videos and photo posts without login.
    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": False,
            "extract_flat": "discard",
            "http_headers": headers,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(profile_url, download=False) or {}
            entries = info.get("entries") or []
            seen = {item["id"] for item in items}
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                media_url = entry.get("webpage_url") or entry.get("url") or ""
                media_id = str(entry.get("id") or "")
                if not media_id or media_id in seen:
                    continue
                seen.add(media_id)
                media_type = "image" if "/photo/" in media_url else "video"
                items.append(
                    {
                        "id": media_id,
                        "type": media_type,
                        "url": media_url,
                        "poster": entry.get("thumbnail") or "",
                        "title": entry.get("title") or (
                            "Foto" if media_type == "image" else "Video"
                        ),
                    }
                )
    except Exception as exc:
        errors.append(f"yt-dlp: {exc}")

    deduplicated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        if item["id"] in seen_ids:
            continue
        seen_ids.add(item["id"])
        deduplicated.append(item)

    return {
        "profile": profile,
        "items": deduplicated,
        "count": len(deduplicated),
        "diagnostics": {"secUid": sec_uid, "errors": errors},
    }


@app.get("/")
def index():
    return send_file(str(BASE_DIR / "templates" / "index.html"), mimetype="text/html")


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/api/profile")
def api_profile():
    raw = request.args.get("q") or request.args.get("username") or ""
    username = normalize_username(raw)
    if not username:
        return jsonify({"error": "Usuario invalido"}), 400
    if request.args.get("refresh") != "1":
        cached = get_cached_profile(username)
        if cached:
            return jsonify(cached)
    result = fetch_profile(username)
    if result.get("count") or result.get("profile", {}).get("followers") is not None:
        cache_profile(username, result)
    return jsonify(result)


@app.post("/api/resolve")
def api_resolve():
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    if not re.match(r"https://(?:www\.)?tiktok\.com/", url):
        return jsonify({"error": "URL de TikTok invalida"}), 400
    try:
        with yt_dlp.YoutubeDL(
            {
                "quiet": True,
                "no_warnings": True,
                "http_headers": {"User-Agent": UA, "Referer": "https://www.tiktok.com/"},
            }
        ) as ydl:
            info = ydl.extract_info(url, download=False) or {}
            if info.get("formats"):
                candidates = [
                    fmt for fmt in info["formats"]
                    if fmt.get("url") and (fmt.get("vcodec") or "none") != "none"
                ]
                candidates.sort(key=lambda fmt: (fmt.get("height") or 0), reverse=True)
                if candidates:
                    return jsonify({"url": candidates[0]["url"], "thumbnail": info.get("thumbnail") or ""})
            if info.get("url"):
                return jsonify({"url": info["url"], "thumbnail": info.get("thumbnail") or ""})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"error": "No se pudo resolver el contenido"}), 404


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, threaded=True)
