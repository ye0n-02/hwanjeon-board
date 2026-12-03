"""Instagram Graph API로 캐러셀 게시."""
from __future__ import annotations

import os
import time

import requests

HOST = os.environ.get("IG_GRAPH_HOST", "graph.facebook.com")
VERSION = os.environ.get("IG_GRAPH_VERSION", "v25.0")


class IGError(RuntimeError):
    pass


class PublishUncertain(IGError):
    """media_publish가 에러를 돌려줬지만 실제로는 올라갔을 수 있는 경우.
    (예: "Application request limit reached"인데 게시물은 올라감)"""


def _api(path: str) -> str:
    return f"https://{HOST}/{VERSION}/{path}"


def _call(method: str, path: str, token: str, **params) -> dict:
    params["access_token"] = token
    r = requests.request(method, _api(path), data=params if method == "POST" else None,
                         params=params if method == "GET" else None, timeout=60)
    body = r.json() if r.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else {"raw": r.text}
    if r.status_code >= 400 or "error" in body:
        err = body.get("error", body)
        raise IGError(f"{method} {path} 실패: {err.get('message', err) if isinstance(err, dict) else err}")
    return body


def whoami(token: str, user_id: str) -> dict:
    return _call("GET", user_id, token, fields="id,username")


def _wait_ready(container: str, token: str, timeout: int = 300) -> None:
    start = time.time()
    while time.time() - start < timeout:
        st = _call("GET", container, token, fields="status_code,status").get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise IGError(f"미디어 처리 실패: {container} {st}")
        time.sleep(10)  # 너무 자주 물으면 앱 호출 한도에 걸린다
    raise IGError(f"미디어 처리 시간 초과: {container}")


def publish_carousel(user_id: str, token: str, media: list[dict], caption: str) -> str:
    """media: [{"type": "image"|"video", "url": "https://..."}] (최대 10개)"""
    children = []
    for m in media:
        if m["type"] == "video":
            # 표지가 영상 첫 프레임(어제 값)으로 잡히지 않게, 오늘 값이 다 넘어간 6초 지점을 썸네일로
            try:
                c = _call("POST", f"{user_id}/media", token, media_type="VIDEO", video_url=m["url"],
                          is_carousel_item="true", thumb_offset="6000")
            except IGError:
                c = _call("POST", f"{user_id}/media", token, media_type="VIDEO", video_url=m["url"], is_carousel_item="true")
        else:
            c = _call("POST", f"{user_id}/media", token, image_url=m["url"], is_carousel_item="true")
        children.append(c["id"])
    for cid in children:
        _wait_ready(cid, token)
    parent = _call("POST", f"{user_id}/media", token, media_type="CAROUSEL", children=",".join(children), caption=caption)
    _wait_ready(parent["id"], token)
    try:
        res = _call("POST", f"{user_id}/media_publish", token, creation_id=parent["id"])
        return res["id"]
    except IGError as e:
        publish_err = e
    # 에러가 나도 실제로는 게시된 경우가 있다. 다시 올리면 중복이 되니까 확인부터 한다.
    time.sleep(30)
    try:
        st = _call("GET", parent["id"], token, fields="status_code").get("status_code")
    except IGError as e:
        raise PublishUncertain(f"{publish_err} / 게시 여부 확인 실패: {e}") from publish_err
    if st != "PUBLISHED":
        raise publish_err  # 확실히 안 올라감: 다시 시도해도 됨
    try:
        recent = _call("GET", f"{user_id}/media", token, fields="id,caption", limit="5").get("data", [])
        for m in recent:
            if (m.get("caption") or "").strip() == caption.strip():
                return m["id"]
    except IGError:
        pass
    raise PublishUncertain(f"{publish_err} / 컨테이너는 PUBLISHED인데 게시물 id를 못 찾음")
