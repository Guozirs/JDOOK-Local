# -*- coding: utf-8 -*-
"""Signing and request bridge backed by the in-app WebView engine.

Same public API as JDOOOK's Chromium bridge. Each JSON payload is executed in a
headless WebView page by com.jdook.local.WebEngine, so JD's own js_security SDK
produces h5st and fetches run from a real JD web origin.
"""

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import requests

from proxy_pool import pool
from account_common import REQUEST_GAP_SECONDS, ROOT_DIR, in_author_task, pause

EDGE_SIGN_SCRIPT = ""
HEADLESS_TIP = ""


class ApiError(RuntimeError):
    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class H5stError(RuntimeError):
    """signing engine error, or no h5st returned."""


def _engine():
    from com.jdook.local import WebEngine
    return WebEngine


def _ask(payload: Dict[str, Any]) -> Dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    try:
        raw = _engine().ask(text)
    except Exception as exc:
        raise H5stError("WebView 签名引擎不可用: %s" % exc) from exc
    try:
        data = json.loads(str(raw))
    except ValueError as exc:
        raise H5stError("WebView 签名引擎返回无法解析: %s" % str(raw)[:200]) from exc
    if not isinstance(data, dict):
        raise H5stError("WebView 签名引擎返回异常: %r" % (data,))
    if data.get("error"):
        raise H5stError(str(data["error"]))
    return data


class EdgeBridge:
    """One account shares the app WebView engine."""

    def __init__(
        self,
        user_agent: Optional[str],
        page: Optional[str] = None,
        cookie: Optional[str] = None,
        extra_env: Optional[Dict[str, str]] = None,
        headless: Optional[str] = None,
    ):
        self.user_agent = user_agent or ""
        self.page = page or ""
        self.cookie = cookie or ""
        if self.user_agent:
            try:
                _engine().setUserAgent(self.user_agent)
            except Exception:
                pass
        if page:
            try:
                self._ask_brief({"op": "goto", "url": page, "marker": ""})
            except Exception:
                pass

    def _ask_brief(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return _ask(payload)

    def sign(
        self,
        function_id: str,
        body: str,
        app_id: str,
        appid: str,
        client: str = "",
        client_version: str = "",
        t: str = "",
    ) -> str:
        data = _ask(
            {
                "functionId": function_id,
                "appId": app_id,
                "appid": appid,
                "client": client,
                "clientVersion": client_version,
                "body": body,
                "t": t,
            }
        )
        h5st = str(data.get("h5st") or "")
        if h5st.count(";") < 5 or ";5.3;" not in h5st:
            raise H5stError("签名引擎没有返回 h5st 5.3: %s" % h5st[:200])
        return h5st

    def browser_post(
        self,
        url: str,
        form: Dict[str, str],
        cookie: str,
        method: str = "POST",
        raw: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "op": "fetch",
            "url": url,
            "form": form,
            "cookie": cookie,
            "method": method,
        }
        if raw:
            payload["raw"] = raw
        return _ask(payload)

    def aar(self, payload: Dict[str, Any]) -> Dict[str, str]:
        data = _ask({"op": "aar", "payload": payload})
        signature = str(data.get("signature") or "")
        if not signature:
            raise H5stError("金融签名失败: %s" % (data,))
        return {
            "nonce": str(data.get("nonce") or ""),
            "signData": str(data.get("signData") or ""),
            "signature": signature,
        }

    def eval_js(self, source: str) -> Any:
        return _ask({"op": "eval", "source": source}).get("value")

    def goto(self, url: str, marker: str = "") -> None:
        _ask({"op": "goto", "url": url, "marker": marker})

    def open_page(self, url: str, wait: int = 2000) -> None:
        _ask({"op": "open", "url": url, "wait": wait})

    def listen(
        self,
        url: str,
        match: str,
        cookie: str,
        wait: int = 10000,
        method: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"op": "listen", "url": url, "match": match, "cookie": cookie, "wait": wait}
        if method:
            payload["method"] = method
        return _ask(payload)

    def sniff(
        self,
        url: str,
        cookie: str,
        wait: int = 6000,
        match: str = "",
        method: str = "",
        limit: int = 40,
        body: int = 40000,
        req: bool = True,
    ) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"op": "sniff", "url": url, "cookie": cookie, "wait": wait, "limit": limit, "body": body, "req": req}
        if match:
            payload["match"] = match
        if method:
            payload["method"] = method
        rows = _ask(payload).get("rows") or []
        return rows if isinstance(rows, list) else []

    def page_info(self) -> Dict[str, Any]:
        return _ask({"op": "page"})

    def eid(self) -> str:
        token = str(_ask({"op": "eid"}).get("eid") or "")
        if not token or token.startswith("__empty__"):
            raise H5stError("没有拿到设备令牌: %s" % token[:180])
        return token

    def close(self) -> None:
        return None


Sent = Union[Tuple[int, str], Tuple[int, str, str]]


def page_send(
    bridge: EdgeBridge,
    url: str,
    form: Dict[str, str],
    cookie: str,
    method: str = "POST",
    raw: str = "",
    *,
    watch_hot: bool = True,
) -> Tuple[int, str, str]:
    """Send the request from the WebView page. Returns status, body and x-api-wl-message."""
    posted = pool.attempt(
        lambda: bridge.browser_post(url, form, cookie, method, raw),
        watch_hot=watch_hot,
    )
    return int(posted.get("status") or 0), str(posted.get("text") or ""), str(posted.get("wl") or "")


def request_json(
    label: str,
    send: Callable[[int], Sent],
    retries: int,
    *,
    network_retry: bool = True,
    zero_retry: bool = True,
    http_prefix: str = "",
    http_note: Optional[Callable[[str], str]] = None,
    check: Optional[Callable[[Dict[str, Any], int], Optional[str]]] = None,
    gap: float = REQUEST_GAP_SECONDS,
) -> Dict[str, Any]:
    last_error: Optional[BaseException] = None
    for attempt in range(1, retries + 1):
        try:
            sent = send(attempt)
        except requests.RequestException as exc:
            if not network_retry:
                raise
            last_error = exc
            print(f"[重试 {attempt}/{retries}] {label} 网络错误: {exc}")
            time.sleep(min(2 * attempt, 6))
            continue
        except H5stError as exc:
            if not network_retry or "页面请求失败" not in str(exc):
                raise
            last_error = exc
            detail = str(exc).splitlines()[0]
            print(f"[重试 {attempt}/{retries}] {label} {detail}")
            time.sleep(min(2 * attempt, 6))
            continue
        status, text = int(sent[0] or 0), str(sent[1] or "")
        note = http_note(str(sent[2] if len(sent) > 2 else "")) if http_note else ""
        if status >= 500 or (zero_retry and status == 0):
            last_error = ApiError(f"HTTP {status}", status, text[:300])
            print(f"[重试 {attempt}/{retries}] {label} HTTP {status}")
            time.sleep(min(2 * attempt, 6))
            continue
        if status != 200:
            raise ApiError(f"{http_prefix}HTTP {status}{note}: {text[:300]}", status)
        try:
            data = json.loads(text)
        except ValueError as exc:
            last_error = exc
            print(f"[重试 {attempt}/{retries}] {label} 响应不是 JSON")
            time.sleep(1)
            continue
        if not isinstance(data, dict):
            raise ApiError(f"响应格式异常: {data!r}")
        if check is not None:
            retry = check(data, attempt)
            if retry is not None:
                print(f"[重试 {attempt}/{retries}] {label} {retry}")
                time.sleep(min(2 * attempt, 6))
                continue
        if gap:
            pause(gap)
        return data
    if isinstance(last_error, H5stError):
        raise H5stError(f"{label} 重试 {retries} 次后仍失败: {last_error}")
    raise ApiError(f"{label} 重试 {retries} 次后仍失败: {last_error}")
