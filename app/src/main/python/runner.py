# -*- coding: utf-8 -*-
"""Local runner: accounts, device profiles, task execution and logs for the JDOOK app."""

import builtins
import io
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import uuid
from typing import Any, Dict, List, Optional, Tuple

_FILES_DIR = ""
_SCRIPT_DIR = ""
_DEVICE: Dict[str, Any] = {}
_STOP = threading.Event()
_STOP_WATCH = None  # type: Optional[threading.Thread]
_TLS = threading.local()
_REAL_ENVIRON = os.environ
_ENV_PROXY = None  # type: Optional["_ThreadEnv"]

APP_VERSION = "16.1.50"
APP_BUILD = "171135"
CHROME_VER = "120.0.6099.230"
BUILD_ID = "UKQ1.231003.002"


class _StopRun(BaseException):
    pass


def hello() -> str:
    return "python ok %s" % sys.version


# --------------------------------------------------------------------- setup

def init(files_dir: str, device_json: str) -> str:
    global _FILES_DIR, _SCRIPT_DIR, _DEVICE
    _FILES_DIR = files_dir
    _SCRIPT_DIR = os.path.join(files_dir, "jdook")
    try:
        _DEVICE = json.loads(device_json or "{}")
    except ValueError:
        _DEVICE = {}
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    os.chdir(_SCRIPT_DIR)
    for key in ("JD_PROXY_API", "FARM_BROWSER", "JD_COOKIE_KEEP_PARAMS", "JD_PUSH_EARNINGS"):
        os.environ.pop(key, None)
    os.environ["JD_PUSH_EARNINGS"] = "0"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.makedirs(os.path.join(_SCRIPT_DIR, "cache", "accounts"), exist_ok=True)
    os.makedirs(os.path.join(_SCRIPT_DIR, "cache", "earnings"), exist_ok=True)
    return json.dumps({"ok": True, "dir": _SCRIPT_DIR, "python": sys.version.split()[0]})


def _ac():
    import account_common
    return account_common


# --------------------------------------------------------------------- accounts store

def _accounts_path() -> str:
    return os.path.join(_FILES_DIR, "accounts.json")


def _load_accounts() -> List[Dict[str, Any]]:
    try:
        with open(_accounts_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("pin")]
    except (OSError, ValueError):
        pass
    return []


def _save_accounts(items: List[Dict[str, Any]]) -> None:
    path = _accounts_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _upsert_account(pin: str, pt_key: str) -> None:
    items = _load_accounts()
    now = int(time.time())
    for item in items:
        if item.get("pin") == pin:
            item["pt_key"] = pt_key
            item["updated_at"] = now
            item["enabled"] = True
            break
    else:
        items.append({"pin": pin, "pt_key": pt_key, "enabled": True, "added_at": now, "updated_at": now})
    _save_accounts(items)


def _parse_cookie(text: str) -> List[Tuple[str, str]]:
    """支持一条或多条 Cookie；pt_key 与 pt_pin 分在两行或顺序混排时也能配对。"""
    text = text or ""
    pairs: List[Tuple[str, str]] = []
    seen = set()

    def add(key: str, pin: str) -> None:
        key = (key or "").strip()
        pin = (pin or "").strip()
        if not key or not pin or pin in seen:
            return
        seen.add(pin)
        pairs.append((key, pin))

    for chunk in re.split(r"[\r\n&]+", text):
        keys = re.findall(r"pt_key=([^;\s&]+)", chunk)
        pins = re.findall(r"pt_pin=([^;\s&]+)", chunk)
        if not keys or not pins:
            continue
        if len(keys) == len(pins):
            for k, p in zip(keys, pins):
                add(k, p)
        elif len(keys) == 1:
            for p in pins:
                add(keys[0], p)
        elif len(pins) == 1:
            for k in keys:
                add(k, pins[0])
    if pairs:
        return pairs
    # 找不到完整片段时，按整段文本里的出现顺序配对
    keys = re.findall(r"pt_key=([^;\s&]+)", text)
    pins = re.findall(r"pt_pin=([^;\s&]+)", text)
    if keys and pins:
        if len(keys) == len(pins):
            for k, p in zip(keys, pins):
                add(k, p)
        elif len(keys) == 1:
            for p in pins:
                add(keys[0], p)
        elif len(pins) == 1:
            for k in keys:
                add(k, pins[0])
    return pairs


def _os_major(release: str) -> int:
    m = re.search(r"(\d+)", str(release or ""))
    value = int(m.group(1)) if m else 14
    if value < 10 or value > 17:
        value = 14
    return value


def _make_ua(device: Dict[str, Any], model: str, os_major: int) -> str:
    return (
        "jdapp;android;%s;;;M/5.0 (Linux; Android %d; %s Build/%s; wv) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/%s "
        "Mobile Safari/537.36;appBuild/%s;lang/zh_CN"
    ) % (APP_VERSION, os_major, model, BUILD_ID, CHROME_VER, APP_BUILD)


def _device_fields() -> Dict[str, str]:
    brand = str(_DEVICE.get("brand") or "google").strip() or "google"
    model = str(_DEVICE.get("model") or "Pixel 7").strip() or "Pixel 7"
    if model.lower() in ("unknown", "k", "null"):
        model = "Pixel 7"
    if brand.lower() in ("unknown", "null"):
        brand = "google"
    major = _os_major(str(_DEVICE.get("release") or "14"))
    return {"brand": brand, "model": model, "os": str(major)}


def _new_profile(pin: str, pt_key: str):
    ac = _ac()
    dev = _device_fields()
    prof = ac.DeviceProfile()
    prof.pt_key = pt_key
    prof.pt_pin = pin
    prof.user_agent = _make_ua(dev, dev["model"], int(dev["os"]))
    prof.d_brand = dev["brand"].lower()
    prof.d_model = dev["model"]
    prof.os_version = dev["os"]
    prof.build = APP_BUILD
    prof.client_version = APP_VERSION
    prof.partner = re.sub(r"[^a-z0-9]", "", dev["brand"].lower()) or "google"
    prof.uuid = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    prof.openudid = prof.uuid
    prof.screen = "440*956"
    prof.nickname = ""
    return prof


def _ensure_profile_fields(prof) -> None:
    ac = _ac()
    dev = _device_fields()
    ua = str(prof.user_agent or "")
    if not ua.lower().startswith("jdapp;"):
        prof.user_agent = _make_ua(dev, dev["model"], int(dev["os"]))
    if not str(prof.d_brand or "").strip():
        prof.d_brand = dev["brand"].lower()
    if not str(prof.d_model or "").strip():
        prof.d_model = dev["model"]
    if not str(prof.os_version or "").strip():
        prof.os_version = dev["os"]
    if not str(prof.build or "").strip():
        prof.build = APP_BUILD
    if not str(prof.client_version or "").strip():
        prof.client_version = APP_VERSION
    if not str(prof.partner or "").strip():
        prof.partner = re.sub(r"[^a-z0-9]", "", str(prof.d_brand or "").lower()) or "google"
    if not str(prof.uuid or "").strip():
        prof.uuid = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    if not str(prof.openudid or "").strip():
        prof.openudid = prof.uuid
    # 让 account_common 按 UA 补齐机型/系统/版本
    if not str(prof.os_version or "").strip() or not str(prof.d_model or "").strip():
        fixed = ac.DeviceProfile(**prof.to_dict())
        prof.os_version = fixed.os_version
        prof.d_model = fixed.d_model
        prof.build = fixed.build
        prof.client_version = fixed.client_version


def _eid_ok(token: str) -> bool:
    token = str(token or "").strip()
    return token.startswith("jdd") and 100 <= len(token) <= 400


def _wg_ok(value: str) -> bool:
    value = str(value or "").strip()
    return value.startswith("jdd01") and 100 <= len(value) <= 600


def _device_wg_path() -> str:
    return os.path.join(_FILES_DIR, "device_wg.txt") if _FILES_DIR else ""


def _remember_wg(wg: str) -> None:
    """wg-sdk-token 是京东 App 指纹 SDK 按设备生成的（BiometricManager 不区分账号），本机留存一份供新账号复用。"""
    wg = str(wg or "").strip()
    if not _wg_ok(wg):
        return
    path = _device_wg_path()
    if not path:
        return
    try:
        old = ""
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                old = fh.read().strip()
        if old == wg:
            return
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(wg)
        os.replace(tmp, path)
    except OSError:
        pass


def _device_wg() -> str:
    path = _device_wg_path()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                wg = fh.read().strip()
            if _wg_ok(wg):
                return wg
        except OSError:
            pass
    # 兼容旧数据：从本机已有的账号缓存里找 SDK 之前生成过、同步过的 wg-sdk-token
    ac_dir = os.path.join(_SCRIPT_DIR, "cache", "accounts") if _SCRIPT_DIR else ""
    if not ac_dir:
        return ""
    try:
        for name in os.listdir(ac_dir):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(ac_dir, name), "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            wg = str(data.get("wg_token") or "").strip()
            if _wg_ok(wg):
                return wg
    except OSError:
        pass
    return ""


def _device_loc_path() -> str:
    return os.path.join(_FILES_DIR, "device_loc.json") if _FILES_DIR else ""


def _loc_ok(area: Any, longitude: Any, latitude: Any) -> bool:
    return bool(str(area or "").strip() and str(longitude or "").strip() and str(latitude or "").strip())


def _remember_location(area: str, longitude: str, latitude: str, tttparams: str = "") -> None:
    """Location (area + lng/lat) is device-level as well: keep the newest valid one for every account."""
    area = str(area or "").strip()
    longitude = str(longitude or "").strip()
    latitude = str(latitude or "").strip()
    if not _loc_ok(area, longitude, latitude):
        return
    path = _device_loc_path()
    if not path:
        return
    data = {"area": area, "longitude": longitude, "latitude": latitude, "tttparams": str(tttparams or "").strip()}
    try:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    prev = json.load(fh)
            except (OSError, ValueError):
                prev = {}
            if isinstance(prev, dict) and all(str(prev.get(k) or "") == data[k] for k in ("area", "longitude", "latitude")):
                return
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _device_location() -> Dict[str, str]:
    path = _device_loc_path()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and _loc_ok(data.get("area"), data.get("longitude"), data.get("latitude")):
                return {k: str(data.get(k) or "") for k in ("area", "longitude", "latitude", "tttparams")}
        except (OSError, ValueError):
            pass
    ac_dir = os.path.join(_SCRIPT_DIR, "cache", "accounts") if _SCRIPT_DIR else ""
    if not ac_dir:
        return {}
    try:
        for name in os.listdir(ac_dir):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(ac_dir, name), "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and _loc_ok(data.get("area"), data.get("longitude"), data.get("latitude")):
                return {k: str(data.get(k) or "") for k in ("area", "longitude", "latitude", "tttparams")}
    except OSError:
        pass
    return {}


def _resolve_location(extras: Dict[str, Any], cookie_text: str, prof: Any) -> Dict[str, str]:
    ac = _ac()
    ttt = str(extras.get("tttparams") or "").strip()
    loc = ac.location_from_values(
        ttt,
        str(extras.get("area") or ""),
        str(extras.get("longitude") or ""),
        str(extras.get("latitude") or ""),
    )
    if not loc:
        parts = str(extras.get("loc") or "").strip().split("|")
        if len(parts) == 3:
            loc = ac.location_from_values("", parts[0], parts[1], parts[2])
    if not loc and not ttt:
        ttt = str(getattr(prof, "tttparams", "") or "")
        if ttt:
            loc = ac.location_from_values(ttt)
    if not loc and "tttparams" in (cookie_text or ""):
        found = ac.raw_tttparams(cookie_text)
        if found:
            loc = ac.location_from_values(found)
            if not ttt:
                ttt = found
    if not loc:
        shared = _device_location()
        if shared:
            loc = {k: shared[k] for k in ("area", "longitude", "latitude") if shared.get(k)}
            if not ttt:
                ttt = shared.get("tttparams", "")
    if not loc:
        return {}
    out = dict(loc)
    if ttt:
        out["tttparams"] = ttt
    return out


def _device_eid_path() -> str:
    return os.path.join(_FILES_DIR, "device_eid.txt") if _FILES_DIR else ""


def _remember_eid(eid: str) -> None:
    """x-api-eid-token 同样是本机 WebView 指纹 SDK 按设备/UA 生成的，同一台设备所有账号一致，本机留存复用。"""
    eid = str(eid or "").strip()
    if not _eid_ok(eid):
        return
    path = _device_eid_path()
    if not path:
        return
    try:
        old = ""
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                old = fh.read().strip()
        if old == eid:
            return
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(eid)
        os.replace(tmp, path)
    except OSError:
        pass


def _device_eid() -> str:
    path = _device_eid_path()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                eid = fh.read().strip()
            if _eid_ok(eid):
                return eid
        except OSError:
            pass
    ac_dir = os.path.join(_SCRIPT_DIR, "cache", "accounts") if _SCRIPT_DIR else ""
    if not ac_dir:
        return ""
    try:
        for name in os.listdir(ac_dir):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(ac_dir, name), "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            eid = str(data.get("eid_token") or "").strip()
            if _eid_ok(eid):
                return eid
    except OSError:
        pass
    return ""


def _fetch_identity(user_agent: str, need_wg: bool = True) -> Tuple[str, str]:
    from com.jdook.local import WebEngine
    WebEngine.setUserAgent(user_agent)
    from edge_bridge import _ask
    data = _ask({"op": "eid", "needWg": bool(need_wg)})
    return str(data.get("eid") or ""), str(data.get("wg") or "")


def _fetch_eid(user_agent: str) -> str:
    return _fetch_identity(user_agent)[0]


def _ensure_eid(prof, force: bool = False) -> Tuple[bool, str]:
    eid_ok = _eid_ok(prof.eid_token)
    wg_ok = _wg_ok(prof.wg_token)
    if not force and eid_ok and wg_ok:
        return True, ""
    last = ""
    # 已有可用 wg-sdk-token（本机设备缓存）时只取 eid，让引擎拿到 jsToken 立刻返回，不再空等 sdkToken
    need_wg = not wg_ok
    attempts = 2 if (force and not eid_ok) else 1
    for idx in range(attempts):
        try:
            token, wg = _fetch_identity(prof.user_agent, need_wg=need_wg)
            if _eid_ok(token):
                prof.eid_token = token.strip()
                eid_ok = True
            if _wg_ok(wg):
                prof.wg_token = wg.strip()
                _remember_wg(prof.wg_token)
                wg_ok = True
                need_wg = False
            if eid_ok:
                _remember_eid(prof.eid_token)
            if eid_ok and wg_ok:
                return True, ""
            if eid_ok:
                last = "已拿到 eid，但未拿到 wg-sdk-token"
            elif token:
                last = "返回的设备令牌格式不对(%s)" % (token[:24] or "空")
            else:
                last = "设备令牌为空"
        except Exception as exc:
            last = str(exc)
            if "WebEngine 未初始化" in last:
                break
        if idx + 1 < attempts:
            time.sleep(1.0)
    if eid_ok:
        return True, ""
    return False, last or "没有拿到设备令牌"


def add_account(cookie_text: str, extras_json: str = "") -> str:
    pairs = _parse_cookie(cookie_text)
    if not pairs:
        return json.dumps({"ok": False, "message": "没有找到 pt_key 或 pt_pin"}, ensure_ascii=False)
    extras: Dict[str, Any] = {}
    try:
        if extras_json:
            loaded = json.loads(extras_json)
            if isinstance(loaded, dict):
                extras = loaded
    except ValueError:
        extras = {}
    wg_new = str(extras.get("wg_token") or "").strip()
    if not (wg_new.startswith("jdd01") and 100 <= len(wg_new) <= 600):
        wg_new = ""
    ac = _ac()
    from urllib.parse import unquote
    existing_pins = {str(x.get("pin") or "") for x in _load_accounts()}
    results = []
    all_ok = True
    for pt_key, pin_raw in pairs:
        pin = unquote(pin_raw).strip()
        is_new = pin not in existing_pins
        try:
            prof = ac.load_profile(pin)
        except Exception:
            prof = None
        if prof is None or not str(prof.user_agent or "").lower().startswith("jdapp;"):
            prof = _new_profile(pin, pt_key)
        else:
            prof.pt_key = pt_key
            prof.pt_pin = pin
        _ensure_profile_fields(prof)
        loc = _resolve_location(extras, cookie_text, prof)
        loc_set = False
        if loc:
            for key in ("area", "longitude", "latitude"):
                value = str(loc.get(key) or "")
                if value and str(getattr(prof, key, "") or "") != value:
                    setattr(prof, key, value)
                    loc_set = True
            ttt_raw = str(loc.get("tttparams") or "")
            if ttt_raw and str(getattr(prof, "tttparams", "") or "") != ttt_raw:
                prof.tttparams = ttt_raw
        if _loc_ok(prof.area, prof.longitude, prof.latitude):
            _remember_location(prof.area, prof.longitude, prof.latitude, prof.tttparams)
        wg_before = str(prof.wg_token or "")
        if wg_new and wg_before != wg_new:
            prof.wg_token = wg_new
        # 先复用本机已有的设备级令牌（eid / wg 都由本机指纹 SDK 按设备/UA 生成，同设备各账号一致）：
        # 本机已有缓存的账号导入时完全不进 WebView，直接秒完成；只有本机从未生成过时才走一次引擎。
        wg_reused = False
        if not _wg_ok(prof.wg_token):
            shared_wg = _device_wg()
            if shared_wg:
                prof.wg_token = shared_wg
                wg_reused = True
        if not _eid_ok(prof.eid_token):
            shared_eid = _device_eid()
            if shared_eid:
                prof.eid_token = shared_eid
        ok_eid, note = _ensure_eid(prof)
        if _eid_ok(prof.eid_token):
            _remember_eid(prof.eid_token)
        if _wg_ok(prof.wg_token):
            _remember_wg(prof.wg_token)
        wg_set = bool(str(prof.wg_token or "").strip()) and str(prof.wg_token or "") != wg_before
        ac.save_profile(prof)
        _upsert_account(pin, pt_key)
        existing_pins.add(pin)
        if not ok_eid:
            all_ok = False
        action = "已添加为新账号" if is_new else "已更新现有账号"
        message = action if ok_eid else ("已保存为新账号" if is_new else "已保存") + "，但设备令牌获取失败：" + note
        if wg_reused:
            message += "（已复用本机 wg-sdk-token）"
        elif wg_set:
            message += "（已同步 wg-sdk-token）"
        elif ok_eid and not _wg_ok(prof.wg_token):
            message += "（未拿到 wg-sdk-token，部分玩法会跳过，可点刷新资料重试）"
        if loc_set:
            message += "（已同步定位参数）"
        results.append({
            "pin": pin,
            "ok": ok_eid,
            "added": is_new,
            "has_wg": bool(str(prof.wg_token or "").strip()),
            "has_loc": bool(_loc_ok(prof.area, prof.longitude, prof.latitude)),
            "message": message,
        })
    return json.dumps({"ok": all_ok, "results": results}, ensure_ascii=False)


def refresh_profiles() -> str:
    ac = _ac()
    out = []
    ok_all = True
    for item in _load_accounts():
        pin = str(item.get("pin") or "")
        prof = ac.load_profile(pin)
        if prof is None:
            out.append({"pin": pin, "ok": False, "message": "缺少设备缓存，请重新导入 Cookie"})
            ok_all = False
            continue
        _ensure_profile_fields(prof)
        if not _wg_ok(prof.wg_token):
            shared_wg = _device_wg()
            if shared_wg:
                prof.wg_token = shared_wg
        if not _eid_ok(prof.eid_token):
            shared_eid = _device_eid()
            if shared_eid:
                prof.eid_token = shared_eid
        ok_eid, note = _ensure_eid(prof, force=True)
        if not _wg_ok(prof.wg_token):
            shared_wg = _device_wg()
            if shared_wg:
                prof.wg_token = shared_wg
        if _wg_ok(prof.wg_token):
            _remember_wg(prof.wg_token)
        ac.save_profile(prof)
        if not ok_eid:
            ok_all = False
        if ok_eid and _wg_ok(prof.wg_token):
            msg = "已刷新（含 wg-sdk-token）"
        elif ok_eid:
            msg = "已刷新（未拿到 wg-sdk-token）"
        else:
            msg = "刷新失败：" + note
        out.append({"pin": pin, "ok": ok_eid, "has_wg": _wg_ok(prof.wg_token), "message": msg})
    return json.dumps({"ok": ok_all, "results": out}, ensure_ascii=False)


def delete_account(pin: str) -> str:
    items = [x for x in _load_accounts() if x.get("pin") != pin]
    _save_accounts(items)
    return json.dumps({"ok": True})


def list_accounts() -> str:
    ac = _ac()
    out = []
    for item in _load_accounts():
        pin = str(item.get("pin") or "")
        info = {
            "pin": pin,
            "enabled": bool(item.get("enabled", True)),
            "has_eid": False,
            "missing": [],
            "message": "",
        }
        try:
            prof = ac.load_profile(pin)
        except Exception:
            prof = None
        if prof is None:
            info["message"] = "缺少设备缓存"
            info["missing"] = ["设备信息"]
        else:
            _ensure_profile_fields(prof)
            info["has_eid"] = _eid_ok(prof.eid_token)
            missing = prof.missing()
            info["missing"] = missing
            info["has_wg"] = bool(str(prof.wg_token or "").strip())
            info["has_loc"] = bool(_loc_ok(prof.area, prof.longitude, prof.latitude))
            info["ua_short"] = str(prof.user_agent or "")[:48]
            if missing:
                info["message"] = "缺少 " + "、".join(missing)
            else:
                info["message"] = "就绪"
        out.append(info)
    return json.dumps(out, ensure_ascii=False)


def _cookie_env() -> str:
    items = []
    for item in _load_accounts():
        if not item.get("enabled", True):
            continue
        pin = str(item.get("pin") or "")
        key = str(item.get("pt_key") or "")
        if pin and key:
            items.append("pt_key=%s;pt_pin=%s;" % (key, pin))
    return "&".join(items)


_PARAM_LABELS = (
    ("pt_key", "pt_key（登录凭证）", True),
    ("pt_pin", "pt_pin（账号）", False),
    ("nickname", "昵称", False),
    ("user_agent", "User-Agent", False),
    ("eid_token", "x-api-eid-token", False),
    ("wg_token", "wg-sdk-token", False),
    ("uuid", "uuid", False),
    ("openudid", "openudid", False),
    ("d_brand", "设备品牌", False),
    ("d_model", "设备型号", False),
    ("os_version", "系统版本", False),
    ("build", "构建号 build", False),
    ("screen", "屏幕分辨率", False),
    ("client_version", "客户端版本", False),
    ("partner", "渠道 partner", False),
    ("area", "地区编码 area", False),
    ("longitude", "经度", False),
    ("latitude", "纬度", False),
    ("network_type", "网络类型", False),
    ("platform", "平台", False),
    ("lang", "语言", False),
    ("tttparams", "tttparams", False),
    ("extra", "extra（附加参数）", False),
    ("verified", "校验状态", False),
    ("verified_at", "校验时间", False),
    ("pt_key_at", "pt_key 抓取时间", False),
    ("union_id", "union_id", False),
)


def account_params(pin: str) -> str:
    pin = str(pin or "").strip()
    meta = None
    for item in _load_accounts():
        if str(item.get("pin") or "") == pin:
            meta = item
            break
    if meta is None:
        return json.dumps({"ok": False, "pin": pin, "message": "账号不存在"}, ensure_ascii=False)
    ac = _ac()
    try:
        prof = ac.load_profile(pin)
    except Exception:
        prof = None
    if prof is None:
        return json.dumps({"ok": False, "pin": pin, "message": "缺少设备缓存，请重新导入 Cookie"}, ensure_ascii=False)
    _ensure_profile_fields(prof)
    data = prof.to_dict()
    items = []
    seen = set()
    for key, label, sensitive in _PARAM_LABELS:
        seen.add(key)
        items.append({
            "key": key,
            "label": label,
            "value": str(data.get(key) or ""),
            "sensitive": sensitive,
        })
    for key, value in data.items():
        if key in seen:
            continue
        items.append({"key": key, "label": key, "value": str(value or ""), "sensitive": False})
    return json.dumps({
        "ok": True,
        "pin": pin,
        "enabled": bool(meta.get("enabled", True)),
        "added_at": int(meta.get("added_at") or 0),
        "updated_at": int(meta.get("updated_at") or 0),
        "has_wg": _wg_ok(prof.wg_token),
        "has_eid": _eid_ok(prof.eid_token),
        "missing": prof.missing(),
        "cookie": prof.cookie,
        "fields": data,
        "items": items,
        "json": json.dumps(data, ensure_ascii=False, indent=2),
    }, ensure_ascii=False)


# --------------------------------------------------------------------- task running

class _LineTap(io.TextIOBase):
    def __init__(self, cb, tag=""):
        self.cb = cb
        self.tag = str(tag or "")
        self.buf = ""

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "replace"

    def reconfigure(self, *args, **kwargs):
        # scripts sometimes call sys.stdout.reconfigure(encoding='utf-8')
        return None

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._emit(line)
        return len(s)

    def _emit(self, line: str):
        if _STOP.is_set():
            raise _StopRun()
        if len(line) > 4000:
            line = line[:4000] + "…"
        if self.tag:
            line = "[%s] %s" % (self.tag, line)
        try:
            self.cb.onLine(line)
        except Exception:
            pass

    def flush(self):
        if self.buf:
            line, self.buf = self.buf, ""
            self._emit(line)

    def isatty(self):
        return False

    def writable(self):
        return True


def _task_name(fname: str) -> str:
    path = os.path.join(_SCRIPT_DIR, fname)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4000)
        m = re.search(r"new Env\(\s*['\"](.+?)['\"]\s*\)", head)
        return m.group(1).strip() if m else fname
    except OSError:
        return fname


def _refresh_accounts_before_run(cb) -> None:
    ac = _ac()
    for item in _load_accounts():
        if not item.get("enabled", True):
            continue
        pin = str(item.get("pin") or "")
        try:
            prof = ac.load_profile(pin)
        except Exception:
            prof = None
        if prof is None:
            cb.onLine("[账号] %s 缺少设备缓存，已跳过，请重新导入 Cookie" % pin)
            continue
        _ensure_profile_fields(prof)
        if not _wg_ok(prof.wg_token):
            shared_wg = _device_wg()
            if shared_wg:
                prof.wg_token = shared_wg
        if not _eid_ok(prof.eid_token):
            shared_eid = _device_eid()
            if shared_eid:
                prof.eid_token = shared_eid
                ac.save_profile(prof)
        if not _eid_ok(prof.eid_token):
            cb.onLine("[账号] %s 设备令牌缺失，正在重新获取…" % pin)
            ok, note = _ensure_eid(prof, force=True)
            ac.save_profile(prof)
            if ok:
                cb.onLine("[账号] %s 设备令牌已更新" % pin)
            else:
                cb.onLine("[账号] %s 设备令牌获取失败：%s" % (pin, note))


def _threads_count(value: Any) -> int:
    try:
        n = int(value or 1)
    except (TypeError, ValueError):
        n = 1
    return max(1, min(9, n))


class _ThreadEnv:
    """按线程隔离 JD_COOKIE 的 os.environ 代理，其余环境变量全部转发真实环境。

    单任务并发所有账号时，每个账号线程在 _TLS.env 里只放自己的 JD_COOKIE，
    脚本里的 os.environ.get("JD_COOKIE") / ready_accounts() 就只会看到当前线程的账号。
    """

    def __init__(self, real):
        self._real = real

    def _local(self):
        env = getattr(_TLS, "env", None)
        return env if isinstance(env, dict) else None

    def __getitem__(self, key):
        env = self._local()
        if env is not None and key in env:
            return env[key]
        return self._real[key]

    def __setitem__(self, key, value):
        env = self._local()
        if env is not None and key in env:
            env[key] = value
            return
        self._real[key] = value

    def __delitem__(self, key):
        env = self._local()
        if env is not None and key in env:
            del env[key]
            return
        del self._real[key]

    def __contains__(self, key):
        env = self._local()
        if env is not None and key in env:
            return True
        return key in self._real

    def get(self, key, default=None):
        env = self._local()
        if env is not None and key in env:
            return env[key]
        return self._real.get(key, default)

    def pop(self, key, *args):
        env = self._local()
        if env is not None and key in env:
            return env.pop(key)
        return self._real.pop(key, *args)

    def setdefault(self, key, default=None):
        env = self._local()
        if env is not None and key in env:
            return env[key]
        return self._real.setdefault(key, default)

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def __iter__(self):
        keys = list(self._real.keys())
        env = self._local()
        if env:
            for key in env.keys():
                if key not in keys:
                    keys.append(key)
        return iter(keys)

    def __len__(self):
        count = len(self._real)
        env = self._local()
        if env:
            for key in env.keys():
                if key not in self._real:
                    count += 1
        return count

    def keys(self):
        return list(iter(self))

    def items(self):
        return [(key, self[key]) for key in self]

    def values(self):
        return [self[key] for key in self]

    def copy(self):
        data = dict(self._real)
        env = self._local()
        if env:
            data.update(env)
        return data

    def __repr__(self):
        return repr(self.copy())


def _install_thread_env() -> None:
    global _ENV_PROXY
    if isinstance(os.environ, _ThreadEnv):
        return
    if _ENV_PROXY is None:
        _ENV_PROXY = _ThreadEnv(os.environ)
    os.environ = _ENV_PROXY


def _account_cookies() -> List[Tuple[str, str]]:
    """按启用账号拆出一条条独立的 JD_COOKIE，供单任务并发所有账号使用。"""
    out: List[Tuple[str, str]] = []
    for item in _load_accounts():
        if not item.get("enabled", True):
            continue
        pin = str(item.get("pin") or "")
        key = str(item.get("pt_key") or "")
        if pin and key:
            out.append((pin, "pt_key=%s;pt_pin=%s;" % (key, pin)))
    return out


class _MuxTap(io.TextIOBase):
    """并发执行时把各线程的 print 转发到该线程自己的行缓冲。"""

    def __init__(self, fallback):
        self.fallback = fallback

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "replace"

    def reconfigure(self, *args, **kwargs):
        return None

    def write(self, s):
        tap = getattr(_TLS, "tap", None)
        if tap is not None:
            return tap.write(s)
        return self.fallback.write(s)

    def flush(self):
        tap = getattr(_TLS, "tap", None)
        try:
            (tap or self.fallback).flush()
        except _StopRun:
            raise
        except Exception:
            pass

    def isatty(self):
        return False

    def writable(self):
        return True


def _install_account_shim() -> None:
    """并发执行时按线程提供当前脚本文件，收益/通知里的任务名才不会串到别的任务。"""
    try:
        import account_common as ac
    except Exception:
        return
    if getattr(ac, "_jdook_thread_shim", False):
        return
    orig_head = ac.running_script_head
    orig_file = getattr(ac, "running_script_file", None)

    def _head():
        path = str(getattr(_TLS, "script_path", "") or "")
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    return fh.read(4000)
            except OSError:
                pass
        return orig_head()

    ac.running_script_head = _head
    if orig_file is not None:
        def _file():
            path = str(getattr(_TLS, "script_path", "") or "")
            if path:
                return os.path.basename(path)
            return orig_file()

        ac.running_script_file = _file
    ac._jdook_thread_shim = True


def _exec_script(path: str) -> None:
    """在独立的全局命名空间里以 __main__ 执行脚本，避免并发调用 runpy 争抢 sys.modules['__main__']。"""
    with open(path, "r", encoding="utf-8") as fh:
        source = fh.read()
    code = compile(source, path, "exec")
    namespace = {
        "__name__": "__main__",
        "__file__": path,
        "__package__": None,
        "__cached__": None,
        "__loader__": None,
        "__spec__": None,
        "__builtins__": builtins,
    }
    exec(code, namespace)


def _run_concurrent(files: List[str], cb, workers: int) -> str:
    global _STOP_WATCH
    total = len(files)
    old_out, old_err = sys.stdout, sys.stderr
    mux = _MuxTap(_LineTap(cb))
    summary_map: Dict[int, Dict[str, str]] = {}
    lock = threading.Lock()
    state = {"stopped": False}
    try:
        sys.stdout = mux
        sys.stderr = mux
        print("========== 开始执行 %d 个任务（并发 %d 线程） ==========" % (total, workers))
        _refresh_accounts_before_run(cb)
        try:
            import jdlocal
            jdlocal.purge_state()
        except Exception:
            pass
        _install_account_shim()
        jobs = []
        for index, fname in enumerate(files, 1):
            base = os.path.basename(fname)
            path = os.path.join(_SCRIPT_DIR, base)
            if base != fname or not os.path.isfile(path):
                cb.onLine("[跳过] %s 不存在" % fname)
                summary_map[index] = {"file": fname, "status": "skip", "detail": "文件不存在"}
                continue
            jobs.append((index, base, path, _task_name(base)))
        q = queue.Queue()
        for job in jobs:
            q.put(job)

        def worker():
            while True:
                try:
                    index, base, path, name = q.get_nowait()
                except queue.Empty:
                    return
                if _STOP.is_set():
                    with lock:
                        state["stopped"] = True
                    return
                try:
                    cb.onTaskStart(base, name)
                except Exception:
                    pass
                cb.onLine("")
                cb.onLine("========== [%d/%d] %s (%s) ==========" % (index, total, name, base))
                tap = _LineTap(cb, tag=name)
                _TLS.tap = tap
                _TLS.script_path = path
                status, detail = "ok", ""
                try:
                    try:
                        _exec_script(path)
                    finally:
                        stop_raised = False
                        try:
                            tap.flush()
                        except _StopRun:
                            stop_raised = True
                        _TLS.tap = None
                        _TLS.script_path = ""
                        if stop_raised:
                            raise _StopRun()
                except _StopRun:
                    status, detail = "stopped", "已停止"
                    state["stopped"] = True
                except SystemExit as exc:
                    code = exc.code
                    if code is None or code == 0:
                        status, detail = "ok", ""
                    else:
                        status, detail = "fail", "退出码 %s" % code
                except BaseException as exc:
                    status = "fail"
                    detail = "%s: %s" % (type(exc).__name__, exc)
                    try:
                        tb = traceback.format_exc()
                        for line in tb.strip().splitlines()[-6:]:
                            cb.onLine("[%s] %s" % (name, line[:400]))
                    except Exception:
                        pass
                finally:
                    _TLS.tap = None
                    _TLS.script_path = ""
                try:
                    cb.onLine("---------- %s：%s%s ----------" % (
                        name, {"ok": "完成", "fail": "失败", "stopped": "已停止", "skip": "跳过"}.get(status, status),
                        ("（%s）" % detail) if detail else ""))
                except Exception:
                    pass
                with lock:
                    summary_map[index] = {"file": base, "name": name, "status": status, "detail": detail}
                try:
                    cb.onTaskEnd(base, status, detail)
                except Exception:
                    pass

        threads = []
        for i in range(min(workers, len(jobs))):
            t = threading.Thread(target=worker, name="jdook-task-%d" % (i + 1))
            t.daemon = True
            threads.append(t)
            t.start()
        for t in threads:
            t.join()
        if state["stopped"] or (_STOP.is_set() and not q.empty()):
            state["stopped"] = True
        try:
            cb.onLine("========== 已停止 ==========" if state["stopped"] else "========== 全部结束 ==========")
        except Exception:
            pass
    finally:
        try:
            mux.flush()
        except BaseException:
            pass
        sys.stdout, sys.stderr = old_out, old_err
        try:
            import jdlocal
            jdlocal.purge_state()
        except Exception:
            pass
    summary = [summary_map[i] for i in sorted(summary_map)]
    ok_count = sum(1 for x in summary if x["status"] == "ok")
    fail_count = sum(1 for x in summary if x["status"] == "fail")
    return json.dumps({
        "ok": True,
        "done": ok_count,
        "failed": fail_count,
        "stopped": bool(state["stopped"]),
        "tasks": summary,
    }, ensure_ascii=False)


def _run_accounts_concurrent(files: List[str], cb, workers: int) -> str:
    """并发所有账号：每个任务内部所有启用账号同时执行（每个账号一个线程、独立 JD_COOKIE），任务之间仍按线程数并发。"""
    total = len(files)
    old_out, old_err = sys.stdout, sys.stderr
    mux = _MuxTap(_LineTap(cb))
    summary_map: Dict[int, Dict[str, str]] = {}
    lock = threading.Lock()
    state = {"stopped": False}
    accounts = _account_cookies()
    try:
        sys.stdout = mux
        sys.stderr = mux
        _install_thread_env()
        print("========== \u5f00\u59cb\u6267\u884c %d \u4e2a\u4efb\u52a1\uff08\u5e76\u53d1\u6240\u6709\u8d26\u53f7\uff0c\u4efb\u52a1\u7ebf\u7a0b %d\uff09 ==========" % (total, workers))
        _refresh_accounts_before_run(cb)
        try:
            import jdlocal
            jdlocal.purge_state()
        except Exception:
            pass
        _install_account_shim()
        q = queue.Queue()
        for index, fname in enumerate(files, 1):
            base = os.path.basename(fname)
            path = os.path.join(_SCRIPT_DIR, base)
            if base != fname or not os.path.isfile(path):
                cb.onLine("[跳过] %s 不存在" % fname)
                summary_map[index] = {"file": fname, "status": "skip", "detail": "文件不存在"}
                continue
            q.put((index, base, path, _task_name(base)))

        def run_account(base: str, path: str, name: str, pin: str, cookie: str, a_index: int, a_total: int):
            if _STOP.is_set():
                return "stopped", "已停止"
            tap = _LineTap(cb, tag="%s·%s" % (name, pin))
            _TLS.tap = tap
            _TLS.script_path = path
            _TLS.env = {"JD_COOKIE": cookie}
            try:
                cb.onLine("")
                cb.onLine("========== [%s] %s · %s\uff08%d/%d\uff09 ==========" % (base, name, pin, a_index, a_total))
            except Exception:
                pass
            status, detail = "ok", ""
            try:
                try:
                    _exec_script(path)
                finally:
                    stop_raised = False
                    try:
                        tap.flush()
                    except _StopRun:
                        stop_raised = True
                    _TLS.tap = None
                    _TLS.script_path = ""
                    _TLS.env = None
                    if stop_raised:
                        raise _StopRun()
            except _StopRun:
                status, detail = "stopped", "已停止"
            except SystemExit as exc:
                code = exc.code
                if code is None or code == 0:
                    status, detail = "ok", ""
                else:
                    status, detail = "fail", "退出码 %s" % code
            except BaseException as exc:
                status = "fail"
                detail = "%s: %s" % (type(exc).__name__, exc)
                try:
                    tb = traceback.format_exc()
                    for line in tb.strip().splitlines()[-6:]:
                        cb.onLine("[%s·%s] %s" % (name, pin, line[:400]))
                except Exception:
                    pass
            finally:
                _TLS.tap = None
                _TLS.script_path = ""
                _TLS.env = None
            try:
                cb.onLine("---------- %s · %s\uff1a%s%s ----------" % (
                    name, pin,
                    {"ok": "完成", "fail": "失败", "stopped": "已停止", "skip": "跳过"}.get(status, status),
                    ("\uff08%s\uff09" % detail) if detail else ""))
            except Exception:
                pass
            return status, detail

        def worker():
            while True:
                if _STOP.is_set():
                    with lock:
                        state["stopped"] = True
                    return
                try:
                    index, base, path, name = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    cb.onTaskStart(base, name)
                except Exception:
                    pass
                if not accounts:
                    cb.onLine("[跳过] %s：没有可执行的账号" % name)
                    with lock:
                        summary_map[index] = {"file": base, "name": name, "status": "skip", "detail": "没有账号"}
                    try:
                        cb.onTaskEnd(base, "skip", "没有账号")
                    except Exception:
                        pass
                    continue
                cb.onLine("")
                cb.onLine("========== [%d/%d] %s (%s)\uff1a\u5e76\u53d1 %d \u4e2a\u8d26\u53f7 ==========" % (index, total, name, base, len(accounts)))
                acct_results: Dict[int, Tuple[str, str]] = {}

                def run_one(ai: int, pin: str, cookie: str):
                    res = run_account(base, path, name, pin, cookie, ai, len(accounts))
                    with lock:
                        acct_results[ai] = res

                acct_threads = []
                for a_index, (pin, cookie) in enumerate(accounts, 1):
                    t = threading.Thread(target=run_one, args=(a_index, pin, cookie), name="jdook-acct-%d" % a_index)
                    t.daemon = True
                    acct_threads.append(t)
                    t.start()
                for t in acct_threads:
                    t.join()
                statuses = [acct_results[i][0] for i in sorted(acct_results)]
                details = [acct_results[i][1] for i in sorted(acct_results) if acct_results[i][1]]
                if any(s == "fail" for s in statuses):
                    t_status, t_detail = "fail", "; ".join(details)[:300]
                elif any(s == "stopped" for s in statuses) or _STOP.is_set():
                    t_status, t_detail = "stopped", "已停止"
                else:
                    t_status, t_detail = "ok", ""
                if t_status == "stopped":
                    with lock:
                        state["stopped"] = True
                ok_accounts = sum(1 for s in statuses if s == "ok")
                try:
                    cb.onLine("---------- %s\uff1a%s\uff08\u8d26\u53f7\u6210\u529f %d / \u5171 %d\uff09 ----------" % (
                        name, {"ok": "完成", "fail": "失败", "stopped": "已停止", "skip": "跳过"}.get(t_status, t_status),
                        ok_accounts, len(statuses)))
                except Exception:
                    pass
                with lock:
                    summary_map[index] = {"file": base, "name": name, "status": t_status, "detail": t_detail}
                try:
                    cb.onTaskEnd(base, t_status, t_detail)
                except Exception:
                    pass

        task_threads = []
        for i in range(min(max(1, workers), max(1, len(files)))):
            t = threading.Thread(target=worker, name="jdook-task-%d" % (i + 1))
            t.daemon = True
            task_threads.append(t)
            t.start()
        for t in task_threads:
            t.join()
        if state["stopped"] or _STOP.is_set():
            state["stopped"] = True
        try:
            cb.onLine("========== 已停止 ==========" if state["stopped"] else "========== 全部结束 ==========")
        except Exception:
            pass
    finally:
        try:
            mux.flush()
        except BaseException:
            pass
        sys.stdout, sys.stderr = old_out, old_err
        _TLS.env = None
        try:
            import jdlocal
            jdlocal.purge_state()
        except Exception:
            pass
    summary = [summary_map[i] for i in sorted(summary_map)]
    ok_count = sum(1 for x in summary if x["status"] == "ok")
    fail_count = sum(1 for x in summary if x["status"] == "fail")
    return json.dumps({
        "ok": True,
        "done": ok_count,
        "failed": fail_count,
        "stopped": bool(state["stopped"]),
        "tasks": summary,
    }, ensure_ascii=False)


def run_tasks(files_json: str, cb, threads: Any = 1, concurrent_accounts: Any = False) -> str:
    global _STOP_WATCH
    _STOP.clear()
    try:
        files = json.loads(files_json)
        if not isinstance(files, list):
            files = []
    except ValueError:
        files = []
    files = [str(x) for x in files if isinstance(x, str)]
    if not files:
        return json.dumps({"ok": False, "message": "没有勾选任务"}, ensure_ascii=False)
    os.chdir(_SCRIPT_DIR)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    cookie = _cookie_env()
    if not cookie:
        return json.dumps({"ok": False, "message": "还没有添加账号"}, ensure_ascii=False)
    os.environ["JD_COOKIE"] = cookie

    workers = _threads_count(threads)
    if bool(concurrent_accounts):
        return _run_accounts_concurrent(files, cb, workers)
    if workers > 1 and len(files) > 1:
        return _run_concurrent(files, cb, workers)

    old_out, old_err = sys.stdout, sys.stderr
    tap = _LineTap(cb)
    summary: List[Dict[str, str]] = []
    stopped = False
    try:
        sys.stdout = tap
        sys.stderr = tap
        print("========== 开始执行 %d 个任务 ==========" % len(files))
        _refresh_accounts_before_run(cb)
        for index, fname in enumerate(files, 1):
            if _STOP.is_set():
                stopped = True
                break
            base = os.path.basename(fname)
            path = os.path.join(_SCRIPT_DIR, base)
            if base != fname or not os.path.isfile(path):
                cb.onLine("[跳过] %s 不存在" % fname)
                summary.append({"file": fname, "status": "skip", "detail": "文件不存在"})
                continue
            name = _task_name(base)
            try:
                cb.onTaskStart(base, name)
            except Exception:
                pass
            cb.onLine("")
            cb.onLine("========== [%d/%d] %s (%s) ==========" % (index, len(files), name, base))
            status, detail = "ok", ""
            try:
                import jdlocal
                jdlocal.purge_state()
                import runpy
                try:
                    runpy.run_path(path, run_name="__main__")
                finally:
                    stop_raised = False
                    try:
                        tap.flush()
                    except _StopRun:
                        stop_raised = True
                    jdlocal.purge_state()
                    if stop_raised:
                        raise _StopRun()
            except _StopRun:
                status, detail = "stopped", "已停止"
                stopped = True
            except SystemExit as exc:
                code = exc.code
                if code is None or code == 0:
                    status, detail = "ok", ""
                else:
                    status, detail = "fail", "退出码 %s" % code
            except BaseException as exc:
                status = "fail"
                detail = "%s: %s" % (type(exc).__name__, exc)
                try:
                    tb = traceback.format_exc()
                    for line in tb.strip().splitlines()[-6:]:
                        cb.onLine(line[:400])
                except Exception:
                    pass
            try:
                cb.onLine("---------- %s：%s%s ----------" % (
                    name, {"ok": "完成", "fail": "失败", "stopped": "已停止", "skip": "跳过"}.get(status, status),
                    ("（%s）" % detail) if detail else ""))
            except Exception:
                pass
            summary.append({"file": base, "name": name, "status": status, "detail": detail})
            try:
                cb.onTaskEnd(base, status, detail)
            except Exception:
                pass
        try:
            cb.onLine("========== 已停止 ==========" if stopped else "========== 全部结束 ==========")
        except Exception:
            pass
    finally:
        try:
            tap.flush()
        except BaseException:
            pass
        sys.stdout, sys.stderr = old_out, old_err
    ok_count = sum(1 for x in summary if x["status"] == "ok")
    fail_count = sum(1 for x in summary if x["status"] == "fail")
    return json.dumps({
        "ok": True,
        "done": ok_count,
        "failed": fail_count,
        "stopped": stopped,
        "tasks": summary,
    }, ensure_ascii=False)


def stop() -> str:
    _STOP.set()
    return "ok"


# --------------------------------------------------------------------- earnings

_EARNINGS_LOCK = threading.Lock()


def earnings_text(pin: str = "") -> str:
    """pin 为空时输出全部账号的收益；指定 pin 时只显示这个账号。"""
    pin = str(pin or "").strip()
    buf = io.StringIO()
    with _EARNINGS_LOCK:
        old_out, old_err = sys.stdout, sys.stderr
        try:
            os.chdir(_SCRIPT_DIR)
            if _SCRIPT_DIR not in sys.path:
                sys.path.insert(0, _SCRIPT_DIR)
            import jdlocal
            jdlocal.purge_state()
            sys.stdout = buf
            sys.stderr = buf
            import jd_sytj
            # jd_sytj 会被缓存复用，过滤函数必须基于原始 loader 并始终还原，避免多次切换账号后叠加过滤
            original = getattr(jd_sytj, "_jdook_original_load_all", None)
            if original is None:
                original = jd_sytj.load_all_earnings
                jd_sytj._jdook_original_load_all = original
            if pin:
                def only_pin():
                    return [row for row in original() if str(row.get("pin") or "") == pin]
                jd_sytj.load_all_earnings = only_pin
            else:
                jd_sytj.load_all_earnings = original
            try:
                jd_sytj.main()
            finally:
                jd_sytj.load_all_earnings = original
        except BaseException as exc:
            buf.write("\n读取收益失败: %s" % exc)
        finally:
            sys.stdout, sys.stderr = old_out, old_err
    text = buf.getvalue().strip()
    if pin and ("没有京豆或红包记录" in text or not text):
        return "账号 %s：最近三天没有收益记录" % pin
    return text if text else "暂无收益记录"
