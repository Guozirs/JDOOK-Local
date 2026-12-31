# -*- coding: utf-8 -*-
"""京喜频道 jxzy_active 一类活动：签到、浏览会场领豆。导入名是 task_jxzy。

京东惊喜、交易指数、手机馆、AI装备、拍拍二手自营、服装美饰、零食广场都是这一套，只是页面、craftId、tttId 不同。
零散小豆里的厨房用品只用签到，浏览任务这次抓包没有完成请求。京东电脑这次抓包只有签到和助力。

1. 签到查询   jxzy_active_querySign          不签 h5st
2. 签到       jxzy_active_drawSign           h5st appId=c50cc
3. 任务列表   jxzy_active_task_queryTaskList 不签 h5st
4. 完成浏览   jxzy_active_task_completeTask  h5st appId=cec1e
5. 领取奖励   jxzy_active_task_rewardTask    h5st appId=573fe

任务状态 1 是去完成，10 是待领取，20/30 是已完成。
body 的 signStr 和权益中心领豆用的是同一套 HMAC-MD5。完成和领奖从活动页面里的浏览器发出。
打开活动页时带上登录态。交易指数没登录会跳到登录页，签到 drawSign 会回 3004 火爆。
今天已经签过再 drawSign 也会回 3004，这时再查一次签到，已签就继续后面的任务。
"""

import json
import time
from typing import Any, Dict, Iterable, Optional

from account_common import apply_device, carried_earnings, pause, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, page_send, request_json
from proxy_pool import HotSkip, pool
from task_common import as_int, compact, open_venue, print_gain, sign_str

API = "https://api.m.jd.com/api"
FORM_APPID = "jx_h5_babel"
CLIENT = "jxh5"
CLIENT_VERSION = "1.2.5"
APP_CODE = "ms1888ebbf"
SIGN_KEY = "xtl_sqg_mall-^&*-damai_(789)_@#$"
H5ST_SIGN = "c50cc"
H5ST_COMPLETE = "cec1e"
H5ST_REWARD = "573fe"

# 1 去完成，10 待领取，20/30 已完成。
STATUS_TODO = 1
STATUS_CLAIM = 10
STATUS_DONE = {20, 30}
# 1 是分享助力，4 是桌面小组件，其余按活动传入的浏览类型。
TYPE_SHARE = 1
TYPE_WIDGET = 4
# 签到：1 可签，2 已签。奖励类型 2 是京豆。
SIGN_PENDING = 1
SIGN_DONE = 2
PRIZE_BEAN = 2
HOT_CODES = {"3004", "147", "40012"}


def bean_count(data: Dict[str, Any]) -> int:
    infos = ((data.get("data") or {}).get("prizeInfos") or [])
    if not isinstance(infos, list):
        return 0
    total = 0
    for row in infos:
        if isinstance(row, dict) and as_int(row.get("prizeType")) == PRIZE_BEAN:
            total += as_int(row.get("discount"))
    return total


def _hot_data(data: Dict[str, Any]) -> bool:
    code = str(data.get("code") or "")
    text = json.dumps(data, ensure_ascii=False)
    return code in HOT_CODES or "火爆" in text


def _sign_info(data: Dict[str, Any]) -> Dict[str, Any]:
    info = data.get("data") if isinstance(data.get("data"), dict) else {}
    return info if isinstance(info, dict) else {}


def _print_signed(title: str, info: Dict[str, Any], signed_detail: bool) -> None:
    if signed_detail:
        days = as_int(info.get("alreadySignDays"))
        print(f"{title}：今天已签到，连续 {days} 天")
    else:
        print(f"{title}：已完成")


def jxzy_call(
    bridge: EdgeBridge,
    account: Any,
    retries: int,
    function_id: str,
    fields: Dict[str, Any],
    h5st_app: str = "",
    watch_hot: bool = True,
) -> Dict[str, Any]:
    def send(_attempt: int):
        t = str(int(time.time() * 1000))
        body = dict(fields)
        body["sceneval"] = 2
        body["buid"] = 325
        body["appCode"] = APP_CODE
        body["time"] = int(t)
        body["signStr"] = sign_str(body, SIGN_KEY)
        body_text = compact(body)
        form = {
            "functionId": function_id,
            "appid": FORM_APPID,
            "t": t,
            "channel": CLIENT,
            "clientVersion": CLIENT_VERSION,
            "client": CLIENT,
            "uuid": account.uuid,
            "openudid": account.openudid or account.uuid,
            "cthr": "1",
            "loginType": "2",
            "body": body_text,
        }
        if h5st_app:
            form["x-api-eid-token"] = account.eid_token
            form["h5st"] = bridge.sign(function_id, body_text, h5st_app, FORM_APPID, CLIENT, CLIENT_VERSION, t)
        return page_send(
            bridge,
            f"{API}?functionId={function_id}",
            form,
            account.cookie,
            watch_hot=watch_hot,
        )

    def check(data: Dict[str, Any], _attempt: int) -> None:
        if str(data.get("code")) == "13":
            raise ApiError("未登录", 13, data)

    return request_json(function_id, send, retries, network_retry=False, check=check)


def sign_jxzy(
    bridge: EdgeBridge,
    account: Any,
    retries: int,
    craft_id: str,
    ttt_id: str,
    page: str = "",
    marker: str = "",
    title: str = "签到",
    sign_query: Optional[Dict[str, Any]] = None,
    signed_detail: bool = True,
) -> int:
    """京喜频道签到，返回这次领到的京豆。page 有值时先打开活动页。"""
    if page:
        bridge.goto(page, marker)
    query = {"source": "jxzy", "craftId": craft_id}
    query.update(sign_query or {})
    query["tttId"] = ttt_id
    query_name = "签到查询" if title == "签到" else title

    def query_sign(watch_hot: bool = True) -> Dict[str, Any]:
        return jxzy_call(
            bridge,
            account,
            retries,
            "jxzy_active_querySign",
            query,
            watch_hot=watch_hot,
        )

    def already_signed() -> Optional[Dict[str, Any]]:
        again = query_sign(watch_hot=False)
        info = _sign_info(again)
        if str(again.get("code")) == "0" and as_int(info.get("status")) == SIGN_DONE:
            return info
        return None

    try:
        data = query_sign()
    except HotSkip:
        info = already_signed()
        if info is None:
            raise
        _print_signed(title, info, signed_detail)
        return 0
    if str(data.get("code")) != "0":
        if _hot_data(data):
            info = already_signed()
            if info is not None:
                _print_signed(title, info, signed_detail)
                return 0
        print(f"{query_name}：{data.get('msg') or data.get('code')}")
        return 0
    info = _sign_info(data)
    if not info:
        print(f"{query_name}：没有数据")
        return 0
    status = as_int(info.get("status"))
    if status == SIGN_DONE:
        _print_signed(title, info, signed_detail)
        return 0
    if status != SIGN_PENDING:
        print(f"{title}：状态 {status}")
        return 0
    item_id = str(info.get("itemId") or "1")
    signed: Dict[str, Any] = {}
    for _ in range(max(1, retries)):
        signed = jxzy_call(
            bridge,
            account,
            1,
            "jxzy_active_drawSign",
            {"itemId": item_id, "craftId": craft_id, "source": "jxzy"},
            H5ST_SIGN,
            watch_hot=False,
        )
        if str(signed.get("code")) == "0":
            break
        if _hot_data(signed):
            done = already_signed()
            if done is not None:
                _print_signed(title, done, signed_detail)
                return 0
            if pool.watch(json.dumps(signed, ensure_ascii=False)):
                continue
        print(f"{title}：{signed.get('msg') or signed.get('code')}")
        return 0
    else:
        print(f"{title}：{signed.get('msg') or signed.get('code') or '失败'}")
        return 0
    beans = bean_count(signed)
    print_gain(title, beans)
    return beans


def activity_url(browse: Dict[str, Any]) -> str:
    rows = browse.get("shoppingActivityList") or []
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and str(row.get("url") or "").startswith("http"):
                return str(row["url"])
    return ""


class JxzyActivity:
    """一个账号做一遍签到和浏览。

    sign_query 是签到查询额外带的字段，browse_types 是要做的浏览 taskType，
    open_venue 为真时浏览前先打开会场地址再等倒计时。
    """

    def __init__(
        self,
        cookie: str,
        page: str,
        craft_id: str,
        ttt_id: str,
        browse_types: Iterable[int] = (3,),
        sign_query: Optional[Dict[str, Any]] = None,
        open_venue: bool = False,
        user_agent: str = "",
        timeout: float = 15,
        retries: int = 3,
    ):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.page = page
        self.craft_id = craft_id
        self.ttt_id = ttt_id
        self.browse_types = set(browse_types)
        self.sign_query = dict(sign_query or {})
        self.open_venue = open_venue
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge = EdgeBridge(self.user_agent, page, self.cookie)

    def close(self) -> None:
        self._bridge.close()

    def call(self, function_id: str, fields: Dict[str, Any], h5st_app: str = "") -> Dict[str, Any]:
        return jxzy_call(self._bridge, self, self.retries, function_id, fields, h5st_app)

    def run(self) -> None:
        try:
            self.do_sign()
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def do_sign(self) -> None:
        self.beans += sign_jxzy(
            self._bridge,
            self,
            self.retries,
            self.craft_id,
            self.ttt_id,
            sign_query=self.sign_query,
        )

    def do_tasks(self) -> None:
        data = self.call(
            "jxzy_active_task_queryTaskList",
            {"source": "jxzy", "craftId": self.craft_id, "tttId": self.ttt_id},
        )
        if str(data.get("code")) != "0":
            print(f"任务列表：{data.get('msg') or data.get('code')}")
            return
        rows = ((data.get("data") or {}).get("taskInfoList") or [])
        if not isinstance(rows, list):
            print("任务列表：格式异常")
            return
        for task in rows:
            if not isinstance(task, dict) or as_int(task.get("showTask")) != 1:
                continue
            self.do_one(task)

    def do_one(self, task: Dict[str, Any]) -> None:
        name = str(task.get("taskName") or "任务")
        task_type = as_int(task.get("taskType"))
        status = as_int(task.get("taskStatus"))
        if task_type == TYPE_SHARE:
            print(f"{name}：需要好友助力，跳过")
            return
        if task_type == TYPE_WIDGET:
            if status in STATUS_DONE:
                print(f"{name}：已领奖")
                return
            print(f"{name}：需要从桌面打开，跳过")
            return
        if task_type not in self.browse_types:
            print(f"{name}：类型 {task_type} 没有完成请求，跳过")
            return
        if status in STATUS_DONE:
            print(f"浏览 {name}：已完成")
            return
        task_id = str(task.get("taskId") or "")
        item_id = str(((task.get("taskProgress") or {}).get("itemId") or ""))
        if not task_id or not item_id:
            print(f"浏览 {name}：缺少任务参数")
            return
        fields = {"craftId": self.craft_id, "taskId": task_id, "itemId": item_id, "taskType": task_type}
        if status == STATUS_TODO:
            browse = ((task.get("extInfo") or {}).get("browseTask") or {})
            wait = as_int(browse.get("browseTime"), 10)
            if wait < 1:
                wait = 10
            if self.open_venue:
                self.open_page(activity_url(browse))
            print(f"浏览 {name}：等待 {wait} 秒")
            pause(wait)
            finished = self.call("jxzy_active_task_completeTask", fields, H5ST_COMPLETE)
            if str(finished.get("code")) != "0":
                print(f"浏览 {name}：{finished.get('msg') or finished.get('code')}")
                return
        elif status != STATUS_CLAIM:
            print(f"浏览 {name}：状态 {status}")
            return
        claimed = self.call("jxzy_active_task_rewardTask", fields, H5ST_REWARD)
        if str(claimed.get("code")) != "0":
            print(f"浏览 {name}：{claimed.get('msg') or claimed.get('code')}")
            return
        beans = bean_count(claimed)
        self.beans += beans
        print(f"浏览 {name}：京豆🥔 x{beans}" if beans else f"浏览 {name}：已领取")

    def open_page(self, url: str) -> None:
        open_venue(url, self.user_agent, self.cookie, self.page, self.timeout)
