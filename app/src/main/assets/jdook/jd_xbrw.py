# -*- coding: utf-8 -*-
'''
new Env('线报任务');
42 8 * * * jd_xbrw.py
版本：20261230
'''
"""
线报任务。短链打开后认落地页，再按活动去做。

当前适配店铺关注有礼、直播间抽奖。
店铺数据来自 Stream 抓包（2026-12-29）和店铺页 shop-react-m-view。
这次短链 https://u.jd.com/h65IMTm 进店铺 shopId=275856340。
店铺页 https://pages.jd.com/app/home 。appid=pages_jd_com，h5st appId=281e2。
直播抽奖页 https://livelottery.jd.com/taro-h5/live-beanCoupon 。
抽奖编号向 XBRW_LOTTERY_API 取，请求带 liveId。

环境变量 XBRW_URL：线报原文，可多行。店铺号或者短链都可以。
一行里可以夹别的文字，有几个店铺号或链接就认几个，可以是 u.jd.com 短链。
关注3豆这类说明跳过。不填则用 DPGZYL_SHOP。
环境变量 XBRW_LOTTERY_API：直播抽奖编号接口，填完整地址。需要自己做接口,详情看readme,不填则不执行直播抽奖。
环境变量 XBRW_PROXY_API：代理提取接口的完整地址，返回一行 ip:port。不填则直连。不读 JD_PROXY_API。

店铺关注有礼：
1. 活动    getShopHomeActivityInfo
   App 店铺页的关注礼包在 followGiftActivityResult。
   旧 m 页在 giftBagDataResult。activityType=9、isVipGift=0 才是关注有礼。
   没有礼包时接口给 desc，例如礼包已领取、不是目标人群，打印这句。
   开卡礼 openCardGiftsInfo 不是这次要领的。
   京豆 prizeType=4，数量在 redWord。followed 是已经关注。
2. 领奖    drawShopGift
   店铺页点关注有礼后走这一条，关注和领奖一起做。
   body 带 shopId、venderId、activityId。
   followCode 为 F10000 或 F0402，且 giftCode 为 200，才算领到。
3. 取关    followShop
   body 带 shopId、follow=false，取消关注当前店铺。
   进入页面时如果已经关注，先取关再重新进店。
   领取成功或失败后都要取关。result.code 为 0 才算取关成功。这条不签 h5st。

直播间抽奖：
1. 编号    XBRW_LOTTERY_API 返回 lotteryId。只收 live-beanCoupon 的豆券抽奖。
2. 面板    happyLotteryPanel  appid=live_activity  h5st appId=3e082
3. 抽奖    happyLottery       appid=live_activity  h5st appId=f35da
   rewardType 是 3 或 13 时按面板上的 rewardValue 计京豆。优惠券不计入。
   已参与、粉丝等级不够、还要邀请好友的场次不抽。

进入店铺时如果已经关注，先取关再重新进店。已经领过、没有礼包或活动结束只打印原因。领取成功或失败后都取关当前店铺。
店铺楼层里的「火爆热卖」不是活动火爆，不换代理。
只累计 prizeType 为 4 的京豆。签名和请求都从对应页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse

import requests

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from proxy_pool import ProxyError, pool
from task_common import as_int, compact, print_gain
from task_interact import InteractClient

API = "https://api.m.jd.com/client.action"
APPID = "pages_jd_com"
H5ST_APP = "281e2"
APP_KEY = "vygmwcxg14ui3jxw"
AREA = "12_978_4459_36521"
FOLLOW_GIFT_TYPE = 9
BEAN_PRIZE = 4
CLAIM_OK = {"F10000", "F0402"}
SIGNED = {"getShopHomeActivityInfo", "drawShopGift"}
LOTTERY_PAGE = "https://livelottery.jd.com/taro-h5/live-beanCoupon"
LOTTERY_APPID = "live_activity"
LOTTERY_CLIENT = "wh5"
H5ST_PANEL = "3e082"
H5ST_DRAW = "f35da"
BEAN_TYPES = {3, 13}
SHARE_TASK = 3
BEAN_MARKS = ("live-beanCoupon", "livelottery.jd.com", "beanCoupon")
SHORT_HOST = "u.jd.com"
SHOP_HOSTS = {
    "shop.m.jd.com",
    "pages.jd.com",
    "mall.jd.com",
    "shop.jd.com",
    "ok.jd.com",
}
ROOM_HOSTS = {"lives.jd.com", "live.jd.com"}
LOTTERY_HOST = "livelottery.jd.com"
LINK_RE = re.compile(r"(?:https?://|openapp\.jdmobile://)\S+|u\.jd\.com/\S+", re.I)
HRL_RE = re.compile(r"""var\s+hrl\s*=\s*['"]([^'"]+)['"]""")
SHOP_ID_RE = re.compile(r"(?:shopId|venderId|shopid|venderid)=(\d{5,16})", re.I)
MALL_RE = re.compile(r"mall\.jd\.com/index-(\d{5,16})\.html", re.I)
BARE_ID_RE = re.compile(r"(?<!\d)(\d{5,16})(?!\d)")
LIVE_ID_RE = re.compile(r"/(\d{5,12})(?:\b|$)")
ROOM_URL_RE = re.compile(r"https?://(?:lives|live|livelottery)\.jd\.com[^'\"\s<>]+")
SHORT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/22F76 Safari/604.1"
    ),
    "Accept": "text/html,application/xhtml+xml",
}
NOTICE = (
    "配合线报使用\n"
    "当前适配：店铺关注有礼、直播间抽奖。\n"
    "环境变量 XBRW_URL：线报原文，可多行。店铺号或者短链都可以。"
    "一行里可以夹别的文字，有几个店铺号或链接就认几个，可以是 u.jd.com 短链。"
    "关注3豆这类说明跳过。不填则用 DPGZYL_SHOP。\n"
    "环境变量 XBRW_LOTTERY_API：直播抽奖编号接口，填完整地址。需要自己做接口,详情看readme,不填则不执行直播抽奖。\n"
    "环境变量 XBRW_PROXY_API：代理提取接口的完整地址，返回一行 ip:port。不填则直连。不读 JD_PROXY_API。"
)


def use_own_proxy() -> None:
    """线报任务只用自己的代理地址，不读共用的 JD_PROXY_API。"""
    own = os.environ.get("XBRW_PROXY_API", "").strip()
    if own:
        os.environ["JD_PROXY_API"] = own
    else:
        os.environ.pop("JD_PROXY_API", None)


class Shop:
    def __init__(self, shop_id: str, vender_id: str = ""):
        self.shop_id = shop_id
        self.vender_id = vender_id or shop_id

    def page(self) -> str:
        return (
            "https://pages.jd.com/app/home?terminalResize=true"
            f"&shopId={self.shop_id}&channelSource=appShop&terminal=flex"
            f"&venderId={self.vender_id}"
        )


class LiveRoom:
    def __init__(self, live_id: str):
        self.live_id = live_id
        self.lottery_ids: List[str] = []

    def add(self, lottery_id: str) -> None:
        text = str(lottery_id or "").strip()
        if text.isdigit() and text not in self.lottery_ids:
            self.lottery_ids.append(text)


Tip = Union[Shop, LiveRoom]


def payload_of(data: Dict[str, Any]) -> Dict[str, Any]:
    for key in ("result", "data"):
        value = data.get(key)
        if isinstance(value, dict):
            return value
    return data


def message_of(data: Dict[str, Any]) -> str:
    inner = payload_of(data)
    for key in ("giftDesc", "msg", "message", "echo"):
        text = str(inner.get(key) or data.get(key) or "").strip()
        if text:
            return text
    return ""


def shop_payload(text: str) -> bool:
    """店铺接口自己的成功包。楼层商品文案里的火爆热卖不是网关火爆。"""
    try:
        data = json.loads(text)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    code = str(data.get("code") if data.get("code") is not None else "")
    if code not in {"0", "200"} and data.get("isSuccess") is not True:
        return False
    return isinstance(data.get("result"), dict)


def gift_bag(info: Dict[str, Any]) -> Dict[str, Any]:
    """关注有礼礼包。App 店铺页在 followGiftActivityResult，旧 m 页在 giftBagDataResult。"""
    bag = info.get("giftBagDataResult")
    if isinstance(bag, dict) and (bag.get("activityId") or bag.get("shopGifts")):
        return bag
    follow = info.get("followGiftActivityResult")
    if not isinstance(follow, dict):
        return {}
    nested = follow.get("giftBagDataResult")
    if isinstance(nested, dict) and (nested.get("activityId") or nested.get("shopGifts")):
        return nested
    if follow.get("activityId") or follow.get("shopGifts"):
        return follow
    return {}


def no_gift_note(info: Dict[str, Any]) -> str:
    follow = info.get("followGiftActivityResult")
    if isinstance(follow, dict):
        text = str(follow.get("desc") or follow.get("giftDesc") or "").strip()
        if text:
            return text
    return "无奖励"


def claimable(bag: Dict[str, Any]) -> bool:
    activity_id = str(bag.get("activityId") or "").strip()
    gifts = bag.get("shopGifts") if isinstance(bag.get("shopGifts"), list) else []
    if not activity_id or not gifts:
        return False
    activity_type = bag.get("activityType")
    if activity_type not in (None, "") and as_int(activity_type) != FOLLOW_GIFT_TYPE:
        return False
    vip = bag.get("isVipGift")
    if vip not in (None, "") and str(vip) != "0":
        return False
    return True


def bean_count(rows: Any) -> int:
    if not isinstance(rows, list):
        return 0
    total = 0
    for row in rows:
        if isinstance(row, dict) and as_int(row.get("prizeType")) == BEAN_PRIZE:
            total += as_int(row.get("redWord"))
    return total


def already_claimed(text: str) -> bool:
    return any(mark in text for mark in ("已领", "已经领", "领过", "已领取"))


def _decode(url: str) -> str:
    text = url.strip().strip("，。,）)\"'")
    for _ in range(2):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def _query(url: str) -> Dict[str, List[str]]:
    parsed = urlparse(url)
    found = parse_qs(parsed.query, keep_blank_values=True)
    _path, _mark, fragment_query = parsed.fragment.partition("?")
    for key, values in parse_qs(fragment_query, keep_blank_values=True).items():
        found.setdefault(key, []).extend(values)
    return found


def _first(query: Dict[str, List[str]], *keys: str) -> str:
    for key in keys:
        values = query.get(key) or []
        text = unquote(values[0]).strip() if values else ""
        if text:
            return text
    return ""


def parse_shop(url: str) -> Optional[Shop]:
    """认店铺号。短链落地页、店铺首页、带 shopId 的地址都收。"""
    text = _decode(url)
    query = _query(text) if "://" in text or "?" in text else {}
    shop_id = _first(query, "shopId", "shopid")
    vender_id = _first(query, "venderId", "venderid")
    if not shop_id:
        matched = MALL_RE.search(text)
        if matched:
            shop_id = matched.group(1)
    if not shop_id:
        matched = SHOP_ID_RE.search(text)
        if matched:
            shop_id = matched.group(1)
    if not shop_id.isdigit():
        return None
    if vender_id and not vender_id.isdigit():
        vender_id = ""
    return Shop(shop_id, vender_id)


def _live_id_from_path(url: str) -> str:
    parsed = urlparse(url)
    for text in (parsed.path, parsed.fragment.split("?", 1)[0]):
        matched = LIVE_ID_RE.search("/" + text.lstrip("/"))
        if matched:
            return matched.group(1)
    return ""


def parse_live(url: str) -> str:
    """认直播间地址。抽奖页带 liveId 也收。唤起京东的 openapp 里嵌着直播间地址也收。"""
    text = _decode(url)
    lowered = text.lower()
    if lowered.startswith("openapp."):
        embedded = ROOM_URL_RE.search(text)
        if embedded:
            live_id = parse_live(embedded.group(0))
            if live_id:
                return live_id
        if "liveplayerroom" not in lowered and "lives.jd.com" not in lowered and "live.jd.com" not in lowered:
            return ""
        matched = re.search(r'["\']id["\']\s*:\s*["\'](\d{5,12})', text)
        if not matched:
            matched = re.search(r"(?:^|[?&])id=(\d{5,12})", text)
        return matched.group(1) if matched else ""
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if host in ROOM_HOSTS:
        live_id = _live_id_from_path(text) or _first(_query(text), "liveId")
    elif host == LOTTERY_HOST:
        live_id = _first(_query(text), "liveId")
    else:
        return ""
    return live_id if live_id.isdigit() else ""


def _normalize_link(link: str) -> str:
    text = link.strip().strip("，。,）)")
    if text.lower().startswith("u.jd.com/"):
        return "https://" + text
    return text


def _hop(url: str, response: Any) -> str:
    headers = getattr(response, "headers", {}) or {}
    location = str(headers.get("Location") or headers.get("location") or "").strip()
    if location:
        return urljoin(url, location)
    body = getattr(response, "text", "") or ""
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    matched = HRL_RE.search(body)
    if matched:
        return matched.group(1)
    shop = parse_shop(body)
    if shop:
        return shop.page()
    matched = ROOM_URL_RE.search(body)
    return matched.group(0) if matched else ""


def _can_fetch(url: str) -> bool:
    return urlparse(url).scheme.lower() in {"http", "https"}


def follow_short(url: str) -> str:
    current = url
    for _ in range(8):
        if parse_shop(current) or parse_live(current) or not _can_fetch(current):
            return current
        response = pool.get(
            current,
            timeout=15,
            allow_redirects=False,
            headers=SHORT_HEADERS,
        )
        hop = _hop(current, response)
        if not hop or hop == current:
            final = str(getattr(response, "url", "") or "")
            return final or current
        current = hop
    return current


def classify_landed(url: str) -> Tuple[str, Optional[Shop], str]:
    shop = parse_shop(url)
    if shop:
        return "shop", shop, ""
    live_id = parse_live(url)
    if live_id:
        return "live", None, live_id
    return "", None, ""


def lottery_api() -> str:
    return os.environ.get("XBRW_LOTTERY_API", "").strip()


def lottery_request_url(live_id: str) -> str:
    base = lottery_api()
    parsed = urlparse(base)
    query = parse_qs(parsed.query, keep_blank_values=True)
    query.pop("refresh", None)
    query["liveId"] = [str(live_id)]
    pairs = []
    for key, values in query.items():
        for value in values:
            pairs.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(pairs)))


def _add_lottery(found: List[str], lottery_id: Any) -> None:
    text = str(lottery_id or "").strip()
    if text.isdigit() and text not in found:
        found.append(text)


def bean_lottery_ids(data: Dict[str, Any]) -> List[str]:
    """只收豆券抽奖编号。红包雨和其他浮层不抽。"""
    found: List[str] = []
    items = data.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            url = str(item.get("activityUrl") or "")
            if any(mark in url for mark in BEAN_MARKS):
                _add_lottery(found, item.get("lotteryId"))
    top_url = str(data.get("activityUrl") or "")
    if not top_url or any(mark in top_url for mark in BEAN_MARKS):
        _add_lottery(found, data.get("lotteryId"))
    return found


_lottery_cache: Dict[str, List[str]] = {}
_lottery_skip_printed = False


def fetch_lottery_ids(live_id: str) -> List[str]:
    if live_id in _lottery_cache:
        return list(_lottery_cache[live_id])
    url = lottery_request_url(live_id)
    try:
        response = requests.get(url, timeout=120)
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"直播间 {live_id}：抽奖编号接口失败 {exc}")
        _lottery_cache[live_id] = []
        return []
    if not isinstance(data, dict) or data.get("ok") is not True:
        note = ""
        if isinstance(data, dict):
            note = str(data.get("echo") or data.get("msg") or data.get("message") or "").strip()
        print(f"直播间 {live_id}：没有豆券抽奖{(' ' + note) if note else ''}")
        _lottery_cache[live_id] = []
        return []
    found = bean_lottery_ids(data)
    _lottery_cache[live_id] = found
    if found:
        print(f"直播间 {live_id}：lotteryId {'、'.join(found)}")
    else:
        print(f"直播间 {live_id}：没有豆券抽奖")
    return list(found)


def skip_live_once() -> None:
    global _lottery_skip_printed
    if _lottery_skip_printed:
        return
    _lottery_skip_printed = True
    print("直播间抽奖：未填 XBRW_LOTTERY_API")


def open_link(link: str) -> Tuple[str, Optional[Shop], str]:
    text = _normalize_link(link)
    kind, shop, live_id = classify_landed(text)
    if kind:
        return kind, shop, live_id
    host = (urlparse(text).hostname or "").lower()
    known = host == SHORT_HOST or host in SHOP_HOSTS or host in ROOM_HOSTS or host == LOTTERY_HOST
    if not known:
        return "", None, ""
    try:
        landed = follow_short(text)
    except (requests.RequestException, ProxyError) as exc:
        kind, shop, live_id = classify_landed(str(exc))
        if kind == "shop" and shop:
            print(f"短链 {text[:120]}：店铺关注有礼 {shop.shop_id}")
            return kind, shop, ""
        if kind == "live":
            print(f"短链 {text[:120]}：直播间抽奖 {live_id}")
            return kind, None, live_id
        return "", None, f"短链打开失败 {text[:120]}：{exc}"
    kind, shop, live_id = classify_landed(landed)
    if kind == "shop" and shop:
        if host == SHORT_HOST:
            print(f"短链 {text[:120]}：店铺关注有礼 {shop.shop_id}")
        return kind, shop, ""
    if kind == "live":
        if host == SHORT_HOST:
            print(f"短链 {text[:120]}：直播间抽奖 {live_id}")
        return kind, None, live_id
    return "", None, f"跳过：短链还没适配 {text[:120]}"


def _line_links(text: str) -> List[str]:
    found: List[str] = []
    for link in LINK_RE.findall(text):
        normal = _normalize_link(link)
        if normal not in found:
            found.append(normal)
    return found


def _line_ids(text: str) -> List[str]:
    """一行里单独出现的店铺号。关注3豆里的 3 不够位数，不会认成店铺号。"""
    cleaned = LINK_RE.sub(" ", text)
    found: List[str] = []
    for shop_id in BARE_ID_RE.findall(cleaned):
        if shop_id not in found:
            found.append(shop_id)
    return found


_tips: Optional[List[Tip]] = None


def tip_list() -> List[Tip]:
    """按行读 XBRW_URL。空行和关注3豆这类说明忽略。短链打开后按落地页匹配任务。"""
    global _tips
    if _tips is not None:
        return _tips
    tips: List[Tip] = []
    shops = set()
    lives = set()
    raw = os.environ.get("XBRW_URL", "") or os.environ.get("DPGZYL_SHOP", "")
    for line in raw.splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        links = _line_links(text)
        ids = _line_ids(text)
        if not links and not ids:
            continue
        for link in links:
            kind, shop, extra = open_link(link)
            if not kind:
                if extra:
                    print(extra)
                continue
            if kind == "shop" and shop and shop.shop_id not in shops:
                shops.add(shop.shop_id)
                tips.append(shop)
            elif kind == "live" and extra:
                if not lottery_api():
                    skip_live_once()
                    continue
                if extra not in lives:
                    lives.add(extra)
                    room = LiveRoom(extra)
                    for lottery_id in fetch_lottery_ids(extra):
                        room.add(lottery_id)
                    tips.append(room)
        for shop_id in ids:
            if shop_id not in shops:
                shops.add(shop_id)
                tips.append(Shop(shop_id))
    _tips = tips
    return tips


class TipClient(InteractClient):
    page = "https://pages.jd.com/app/home"
    headless = "接口会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.shop = Shop("0")

    def use_page(self, page: str, marker: str = "") -> None:
        self.page = page
        if self._bridge is not None:
            self._bridge.goto(page, marker)

    def use_shop(self, shop: Shop) -> None:
        self.shop = shop
        self.use_page(shop.page(), shop.shop_id)

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version

        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            form = {
                "functionId": function_id,
                "appid": APPID,
                "client": self.client,
                "clientVersion": client_version,
                "uuid": self.uuid,
                "t": stamp,
                "area": self.profile.area or AREA,
                "realTimeArea": self.profile.area or AREA,
                "xAPIClientLanguage": "zh_CN",
                "x_app_key": APP_KEY,
                "x-api-eid-token": self.eid_token,
                "body": body_text,
            }
            screen = str(self.profile.screen or "").strip()
            if screen:
                form["screen"] = screen
            if function_id in SIGNED:
                form["h5st"] = bridge.sign(
                    function_id, body_text, H5ST_APP, APPID, self.client, client_version, stamp
                )
            url = API + "?" + urlencode({"functionId": function_id})
            # 店铺楼层会带「火爆热卖」。成功包里的这段文案不换代理。
            status, text, wl = page_send(bridge, url, form, self.cookie, watch_hot=False)
            if text and "火爆" in text and not shop_payload(text) and pool.watch(text):
                raise H5stError("页面请求失败: 活动火爆")
            return status, text, wl

        return request_json(function_id, send, self.retries, zero_retry=False)

    def lottery_call(self, function_id: str, body: Dict[str, Any], app_id: str) -> Dict[str, Any]:
        body_text = compact(body)
        version = self.profile.client_version or "16.1.90"

        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            form = {
                "client": LOTTERY_CLIENT,
                "loginType": "2",
                "clientVersion": version,
                "t": stamp,
                "functionId": function_id,
                "appid": LOTTERY_APPID,
                "body": body_text,
                "x-api-eid-token": self.eid_token,
            }
            form["h5st"] = bridge.sign(
                function_id, body_text, app_id, LOTTERY_APPID, LOTTERY_CLIENT, version, stamp
            )
            return page_send(bridge, API, form, self.cookie)

        return request_json(function_id, send, self.retries)

    def activity(self) -> Dict[str, Any]:
        data = self.call(
            "getShopHomeActivityInfo",
            {"shopId": self.shop.shop_id, "venderId": self.shop.vender_id},
        )
        info = payload_of(data)
        if not info:
            raise ApiError(message_of(data) or "没有店铺活动", payload=data)
        return info

    def claim(self, activity_id: str) -> Dict[str, Any]:
        return self.call(
            "drawShopGift",
            {
                "shopId": self.shop.shop_id,
                "venderId": self.shop.vender_id,
                "activityId": activity_id,
            },
        )

    def unfollow(self) -> None:
        try:
            data = self.call("followShop", {"shopId": self.shop.shop_id, "follow": False})
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"取关 店铺：{exc}")
            return
        result = payload_of(data)
        code = str(result.get("code") if result.get("code") is not None else data.get("code") or "")
        note = message_of(data)
        if code in {"0", "0.0"} or any(mark in note for mark in ("已取消", "取消成功", "未关注")):
            print_gain("取关 店铺", 0)
            return
        print(f"取关 店铺：{note or '取消失败'}")

    def run_shop(self, shop: Shop) -> None:
        self.use_shop(shop)
        print(f"店铺 {shop.shop_id}")
        try:
            info = self.activity()
            if bool(info.get("followed")):
                self.unfollow()
                self.use_shop(shop)
                info = self.activity()
            bag = gift_bag(info)
            if not claimable(bag):
                print(f"关注有礼：{no_gift_note(info)}")
                return
            activity_id = str(bag.get("activityId") or "").strip()
            gifts = bag.get("shopGifts") if isinstance(bag.get("shopGifts"), list) else []
            beans = bean_count(gifts)
            data = self.claim(activity_id)
            result = payload_of(data)
            follow_code = str(result.get("followCode") or "")
            gift_code = str(result.get("giftCode") or "")
            note = message_of(data)
            if follow_code in CLAIM_OK and gift_code == "200":
                self.beans += beans
                print_gain("关注有礼", beans)
                return
            if already_claimed(note):
                print(f"关注有礼：{note}")
                return
            print(f"关注有礼：{note or '领取失败'}")
        finally:
            self.unfollow()

    def panel(self, live_id: str, lottery_id: str) -> Dict[str, Any]:
        data = self.lottery_call(
            "happyLotteryPanel",
            {
                "liveId": live_id,
                "lotteryId": lottery_id,
                "hasDone": "1.0",
                "pageId": "Live_Room",
            },
            H5ST_PANEL,
        )
        self._ensure_lottery(data, f"抽奖 {lottery_id}")
        inner = data.get("data")
        return inner if isinstance(inner, dict) else {}

    def draw(self, live_id: str, lottery_id: str) -> Dict[str, Any]:
        data = self.lottery_call(
            "happyLottery",
            {"liveId": live_id, "lotteryId": lottery_id},
            H5ST_DRAW,
        )
        self._ensure_lottery(data, f"抽奖 {lottery_id}")
        inner = data.get("data")
        return inner if isinstance(inner, dict) else {}

    def _ensure_lottery(self, data: Dict[str, Any], title: str) -> None:
        code = str(data.get("code") if data.get("code") is not None else "")
        sub = str(data.get("subCode") if data.get("subCode") is not None else "0")
        if code in {"0", "0.0"} and sub in {"0", "0.0", ""}:
            return
        if sub == "3":
            raise ApiError(f"{title}：请先登录", sub, data)
        message = data.get("msg") or data.get("echo") or data.get("message") or sub or code
        raise ApiError(f"{title}：{message}", sub or code, data)

    def play(self, live_id: str, lottery_id: str) -> None:
        info = self.panel(live_id, lottery_id)
        reward = info.get("lotteryRewardDetail") if isinstance(info.get("lotteryRewardDetail"), dict) else {}
        name = str(info.get("authorName") or lottery_id)
        title = f"抽奖 {name}"
        if info.get("fansLevelPassed") is False:
            level = str(info.get("fansLevelName") or "")
            extra = f" {level}" if level else ""
            print(f"{title}：粉丝等级不够{extra}")
            return
        if info.get("joined") is True:
            print(f"{title}：已参与")
            return
        if as_int(info.get("taskType"), -1) == SHARE_TASK and as_int(info.get("taskStatus"), -1) == 0:
            print(f"{title}：需要邀请好友")
            return
        result = self.draw(live_id, lottery_id)
        if as_int(result.get("rewardResult")) != 1:
            print(f"{title}：{result.get('rewardTitle') or '未中奖'}")
            return
        kind = as_int(reward.get("rewardType"))
        if kind in BEAN_TYPES:
            beans = as_int(reward.get("rewardValue"))
            self.beans += beans
            print_gain(title, beans)
            return
        label = str(reward.get("couponText") or reward.get("rewardValue") or name)
        print_gain(f"抽奖 {label}", 0)

    def run_live(self, room: LiveRoom) -> None:
        self.use_page(LOTTERY_PAGE, "live-beanCoupon")
        print(f"直播间 {room.live_id}")
        if not room.lottery_ids:
            print(f"直播间 {room.live_id}：没有豆券抽奖")
            return
        for lottery_id in room.lottery_ids:
            try:
                self.play(room.live_id, lottery_id)
            except ApiError as exc:
                if "火爆" in str(exc):
                    raise
                print(exc)

    def run(self) -> None:
        try:
            tips = tip_list()
            if not tips:
                print("XBRW_URL 没有可做的线报")
                return
            for tip in tips:
                try:
                    if isinstance(tip, Shop):
                        self.run_shop(tip)
                    else:
                        self.run_live(tip)
                except (ApiError, H5stError) as exc:
                    if "火爆" in str(exc):
                        raise
                    if isinstance(tip, Shop):
                        print(f"店铺 {tip.shop_id}：{exc}")
                    else:
                        print(f"直播间 {tip.live_id}：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    use_own_proxy()
    run_main(
        lambda cookie: TipClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice=NOTICE,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
