"""
YouTube Data API v3 自動アップロード＆OAuth認証モジュール（requestsのみで軽量完結）
- Refresh Token方式のため、一度連携すれば期限切れなしでクラウドから半永久的に自動投稿可能
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


def is_youtube_ready(env: dict[str, str]) -> bool:
    return all(
        bool(env.get(k, "").strip())
        for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
    )


def build_youtube_auth_url(client_id: str, redirect_uri: str) -> str:
    """Googleログイン＆YouTubeアップロード許可用のOAuth認証URLを生成する。"""
    params = {
        "client_id": client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": YOUTUBE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_youtube_code(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """OAuthコールバックの認証コードを永続的な refresh_token に交換する。"""
    try:
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code.strip(),
                "client_id": client_id.strip(),
                "client_secret": client_secret.strip(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("refresh_token"):
            return {
                "ok": True,
                "refresh_token": data["refresh_token"],
                "access_token": data.get("access_token", ""),
            }
        if resp.status_code == 200 and not data.get("refresh_token"):
            return {
                "ok": False,
                "error": "refresh_token が返却されませんでした。Googleアカウントの権限設定から本アプリを削除して再認証してください。",
            }
        return {"ok": False, "error": f"Googleトークン交換エラー ({resp.status_code}): {data}"}
    except Exception as e:
        return {"ok": False, "error": f"Googleトークン通信エラー: {e}"}


def get_youtube_access_token(env: dict[str, str]) -> dict[str, Any]:
    """保存済みの refresh_token から最新の access_token を自動取得する。"""
    if not is_youtube_ready(env):
        return {"ok": False, "error": "YouTube API設定が未完了です（設定タブからGoogleログイン連携してください）。"}
    try:
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": env["YOUTUBE_CLIENT_ID"].strip(),
                "client_secret": env["YOUTUBE_CLIENT_SECRET"].strip(),
                "refresh_token": env["YOUTUBE_REFRESH_TOKEN"].strip(),
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("access_token"):
            return {"ok": True, "access_token": data["access_token"]}
        return {"ok": False, "error": f"YouTubeアクセストークン更新失敗 ({resp.status_code}): {data}"}
    except Exception as e:
        return {"ok": False, "error": f"YouTube認証通信エラー: {e}"}


def upload_video_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    env: dict[str, str],
    privacy_status: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """YouTube Data API v3 Resumable Upload でMP4動画を自動アップロードする。"""
    if not video_path.exists():
        return {"ok": False, "error": f"動画ファイルが見つかりません: {video_path}"}

    token_res = get_youtube_access_token(env)
    if not token_res.get("ok"):
        return token_res
    access_token = token_res["access_token"]

    privacy = (privacy_status or env.get("YOUTUBE_PRIVACY_STATUS", "public")).strip().lower()
    if privacy not in ("public", "unlisted", "private"):
        privacy = "public"

    video_size = video_path.stat().st_size
    metadata = {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": tags or ["Shorts", "日本株", "スイングトレード", "株式投資", "楽天証券", "かぶミニ"],
            "categoryId": "27",  # Education
            "defaultLanguage": "ja",
            "defaultAudioLanguage": "ja",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    try:
        # 1. Resumable Upload セッション開始
        init_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(video_size),
            "X-Upload-Content-Type": "video/mp4",
        }
        r_init = requests.post(
            f"{YOUTUBE_UPLOAD_URL}?uploadType=resumable&part=snippet,status",
            headers=init_headers,
            data=json.dumps(metadata, ensure_ascii=False).encode("utf-8"),
            timeout=30,
        )
        if r_init.status_code not in (200, 201):
            return {"ok": False, "error": f"YouTubeアップロード開始エラー ({r_init.status_code}): {r_init.text[:400]}"}

        upload_url = r_init.headers.get("Location")
        if not upload_url:
            return {"ok": False, "error": "YouTubeアップロードURL(Location)が取得できませんでした。"}

        # 2. MP4本体をアップロード
        with video_path.open("rb") as f:
            video_bytes = f.read()

        put_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Length": str(video_size),
            "Content-Type": "video/mp4",
        }
        r_put = requests.put(upload_url, headers=put_headers, data=video_bytes, timeout=180)
        if r_put.status_code in (200, 201):
            res_data = r_put.json()
            vid = res_data.get("id", "")
            actual_privacy = res_data.get("status", {}).get("privacyStatus", privacy)
            return {
                "ok": True,
                "video_id": vid,
                "url": f"https://www.youtube.com/shorts/{vid}" if vid else "",
                "privacy_status": actual_privacy,
            }
        return {"ok": False, "error": f"YouTube動画送信エラー ({r_put.status_code}): {r_put.text[:400]}"}
    except Exception as e:
        return {"ok": False, "error": f"YouTubeアップロード通信エラー: {e}"}
