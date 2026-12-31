# -*- coding: utf-8 -*-
'''
new Env('家居馆');
27 16 * * * jd_jjg.py
版本：20261230
'''
"""
家居馆签到、添加楼层和浏览领豆，再按分享码助力。

数据来自 Fiddler 抓包 家具馆.har（2026-11-19）、家居修复.har（2026-12-30）。
页面 https://pro.m.jd.com/mall/active/2H8G6a7JecjqHH3t1ZWSoJjPtziP/index.html
babelChannel=ttt15。这次抓包带 useFoldTab=1、embedMTab=1。浏览任务先打开会场，等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

添加楼层是 hc_fixed_floor_addFloorPreTask、hc_fixed_floor_addFloorSendPrize，不签 h5st。
预检 data 为 true 再领奖。奖品名称是京豆才计入。

助力是 jxzy_active_signHelp，h5st appId=f85a9。
签到查询 commonConfig.shareBabelChannel 是 ttt501。助力码是 helpTask.shareId，分享链接上的参数是 sign_share_id。
code=0 成功。3036 是今天已经帮过这位好友。3035 是不能给自己助力。
第一个号先助力服务器下发的助力码，其他的助力第一个号。不助力自己。
助力码按这次运行记在内存里，不读不写缓存文件。个人设置里的上报号取到自己的码后上报服务器。
助力没成功也继续签到和浏览。

完成、领奖和助力从家居馆页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, Optional, Tuple

import requests

from proxy_pool import HotSkip, ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    check_login,
    notify,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, H5stError
from task_common import BEAN, as_int, compact, print_gain
from task_jxzy import JxzyActivity

PAGE_ID = "2H8G6a7JecjqHH3t1ZWSoJjPtziP"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId="
    + PAGE_ID
    + "&babelChannel=ttt15&useFoldTab=1&embedMTab=1"
)
CRAFT_ID = "69ae8eb86a31c802e19f9f8f"
TTT_ID = "ttt15"
SHARE_TTT = "ttt501"
# 3 是浏览会场。
BROWSE_TYPES = {3}
H5ST_HELP = "f85a9"
HELP_DONE = 3036
HELP_SELF = 3035

API = "https://api.m.jd.com/api"
FLOOR_KEY = "28d7b03b76854ea6b7466052e99e5b21"
FLOOR_EXT = {
    "activityId": "01341504",
    "pageId": "6531715",
    "moduleId": 133774993,
    "encodeActivityId": PAGE_ID,
    "babelChannel": TTT_ID,
}

_live_codes: Dict[str, str] = {}


def app_client(user_agent: str) -> str:
    if "android" in (user_agent or "").lower():
        return "android"
    return "apple"


class JiajuActivity(JxzyActivity):
    def __init__(self, cookie: str, pin: str):
        super().__init__(cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, open_venue=True)
        self.pin = pin
        self.share_id = ""

    def run(self, code: str = "", label: str = "") -> None:
        try:
            self.add_floor()
            self.do_sign()
            self.remember()
            if code:
                self.assist_one(label or code, code)
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def remember(self) -> None:
        data = self.call(
            "jxzy_active_querySign",
            {"source": "jxzy", "craftId": self.craft_id, "tttId": SHARE_TTT},
        )
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        task = info.get("helpTask") if isinstance(info.get("helpTask"), dict) else {}
        share = str(task.get("shareId") or "").strip()
        self.share_id = share
        if share:
            _live_codes[self.pin] = share
        from author_tasks import author_owner, report_jjg_code

        if author_owner(self.pin) and share:
            report_jjg_code(self.pin, share)

    def assist_one(self, label: str, code: str) -> None:
        if self.share_id and code == self.share_id:
            print(f"助力 {label}：是自己，跳过")
            self._note_author(label, "self", "是自己，跳过")
            return
        try:
            status, message = self._help(code)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"助力 {label}：{exc}")
            self._note_author(label, "fail", str(exc))
            return
        if status == "ok":
            print(f"助力 {label}：已完成")
        else:
            print(f"助力 {label}：{message}")
        self._note_author(label, status, message if status != "ok" else "已完成")

    def _help(self, code: str) -> Tuple[str, str]:
        data = self.call(
            "jxzy_active_signHelp",
            {
                "source": "jxzy",
                "craftId": self.craft_id,
                "shareId": code,
                "tttId": SHARE_TTT,
            },
            H5ST_HELP,
        )
        text = str(data.get("msg") or data.get("message") or "")
        try:
            number = int(data.get("code"))
        except (TypeError, ValueError):
            number = -1
        if number == 0:
            return "ok", "已完成"
        if number == HELP_DONE or any(word in text for word in ("已经帮过", "已助力", "助力过")):
            return "done", text or "您今天已经帮过这位好友啦"
        if number == HELP_SELF or "自己" in text:
            return "self", text or "无法为自己助力"
        if any(word in text for word in ("上限", "足够", "已满", "次数已")):
            return "full", text or "助力次数已满"
        return "fail", text or str(data.get("code") or "失败")

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "作者":
            return
        from author_tasks import author_code, note_author_assist

        note_author_assist("家居馆", self.pin, status, reason, code=author_code())

    def add_floor(self) -> None:
        ready = self.floor_call("hc_fixed_floor_addFloorPreTask")
        if ready is None:
            return
        if not ready.get("success"):
            print(f"添加楼层：{ready.get('msg') or ready.get('code')}")
            return
        if ready.get("data") is not True:
            print("添加楼层：已完成")
            return
        claimed = self.floor_call("hc_fixed_floor_addFloorSendPrize")
        if claimed is None:
            return
        if not claimed.get("success"):
            print(f"添加楼层：{claimed.get('msg') or claimed.get('code')}")
            return
        prize = claimed.get("data") or {}
        if not isinstance(prize, dict):
            prize = {}
        beans = as_int(prize.get("prizeValue")) if str(prize.get("prizeName") or "") == BEAN else 0
        self.beans += beans
        print_gain("添加楼层", beans)

    def floor_call(self, function_id: str) -> Optional[Dict[str, Any]]:
        profile = self.profile
        form = {
            "functionId": function_id,
            "body": compact({"addFloorBusinessLineKey": FLOOR_KEY}),
            "appid": "home-marketing",
            "loginType": "2",
            "client": app_client(self.user_agent),
            "osVersion": profile.os_version,
            "networkType": profile.network_type or "wifi",
            "d_model": profile.d_model,
            "d_brand": profile.d_brand,
            "openudid": self.openudid or self.uuid,
            "clientVersion": profile.client_version,
            "ext": compact(FLOOR_EXT),
            "t": str(int(time.time() * 1000)),
        }
        if profile.screen:
            form["screen"] = profile.screen
        area = str(profile.area or "").replace("-", "_")
        if area:
            form["area"] = area
            form["gpsArea"] = area
        headers = {
            "User-Agent": self.user_agent,
            "Referer": self.page,
            "Origin": "https://pro.m.jd.com",
            "Cookie": self.cookie,
        }
        try:
            resp = pool.post(API, params=form, headers=headers, timeout=self.timeout)
        except (HotSkip, ProxyError):
            raise
        except requests.RequestException as exc:
            print(f"添加楼层：{exc}")
            return None
        try:
            data = resp.json()
        except ValueError:
            print("添加楼层：响应不是 JSON")
            return None
        if not isinstance(data, dict):
            print("添加楼层：响应格式异常")
            return None
        return data


def main() -> None:
    notify("第一个号助力作者，其他的助力第一个号")
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > 1 and not missed_first and not _live_codes.get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        from author_tasks import author_code, author_open

        label = ""
        code = ""
        if author_open("家居馆", index == 1):
            label, code = "作者", author_code()
        elif index > 1 and first_pin != name:
            code = _live_codes.get(first_pin, "")
            label = first_pin
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if code:
            print(f"助力顺序：{label}")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        with account_session(profile):
            signed_in = check_login(cookie, index, name)
            if signed_in is LOGIN_HOT:
                continue
            if not signed_in:
                failed += 1
                continue
            ok = run_account(
                name,
                lambda cookie=cookie, name=name, code=code, label=label: JiajuActivity(cookie, name).run(code, label),
                retry_reason="准备重试该账号",
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ApiError(f"{failed}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
