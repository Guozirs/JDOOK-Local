# -*- coding: utf-8 -*-
'''
new Env('AI装备');
21 0 * * * jd_aizb.py
版本：20261230
'''
"""
AI装备：签到、浏览会场领豆，再按分享码助力，然后抽奖、做会场任务，有次数再抽。

签到和浏览的数据来自 Fiddler 抓包 AI装备.har（2026-11-15）。
页面 https://pro.m.jd.com/mall/active/3skw64E2o8zoGcqm41gsewXHgdvR/index.html
babelChannel=ttt51。签到是手动领取。浏览会场先打开地址，等倒计时，再完成，再领奖。这次倒计时是 5 秒。
签到和浏览的接口见 utils/task_jxzy.py。小组件要从桌面点开，跳过。

助力来自 Fiddler 抓包 ai装备助力.har（2026-12-30）。和手机馆、京东惊喜同一套：
jxzy_active_signHelp，h5st appId=f85a9。分享页 babelChannel=ttt99。
助力码是签到查询 helpTask.shareId，分享链接上的参数是 sign_share_id。
code=0 成功。3036 是今天已经帮过这位好友。3035 是不能给自己助力。
第一个号先助力服务器下发的助力码，其他的助力第一个号。不助力自己。
助力码按这次运行记在内存里，不读不写缓存文件。个人设置里的上报号取到自己的码后上报服务器。
助力没成功也继续签到、浏览和抽奖。抽奖首页的 inviter 不是这次助力用的码。

抽奖和会场任务来自 Fiddler 抓包 AI装备抽奖.har（2026-11-19）。业务请求都在 api.m.jd.com，appid=activities_platform。
linkId=NSQSfVYLpEfSOmdbM1aByQ。

1. 首页进入   apReportTaskPreInfo       h5st 固定为 null，body 带 babelChannel=ttt51
2. 进首页     inviteFissionBeforeHome   h5st appId=02f8d
              inviteFissionHome         h5st appId=eb67b
   inviter 固定为空。抽奖这层这次抓包没有助力请求。
3. 抽奖       inviteFissionPoll         h5st appId=b3f11
              inviteFissionDrawPrize    h5st appId=c02c6
   先查次数再抽。次数看首页 prizeNum。80202 不换代理。次数少了按已完成继续抽，次数没少才是火爆，等几秒再试。
4. 任务       apTaskList、apsDoTask
   这次 6 个都是不计时浏览会场，timeLimitSwitch=0，直接 apsDoTask，itemId 用任务上的会场地址。
   奖励是抽奖次数。做完再按首页次数抽。其他类型只打印后跳过。单个任务失败继续下一个。

奖励当场发。只累计京豆。抽奖次数另打印，不计入京豆。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_ap import AREA, CHANNEL, ap_form, ensure_ok, is_ok, page_call
from task_common import as_int, compact, money_text, print_gain, red_amount, titled
from task_jxzy import JxzyActivity
from task_plus import message_of

PAGE_ID = "3skw64E2o8zoGcqm41gsewXHgdvR"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId=8tHNdJLcqwqhkLNA8hqwNRaNu5f&babelChannel=ttt51&embedMTab=1"
)
LOTTERY_PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html"
CRAFT_ID = "6a66f5511177f59203da3347"
TTT_ID = "ttt51"
SHARE_TTT = "ttt99"
# 2、3 是浏览。
BROWSE_TYPES = {2, 3}
H5ST_HELP = "f85a9"
HELP_DONE = 3036
HELP_SELF = 3035

_live_codes: Dict[str, str] = {}

LINK_ID = "NSQSfVYLpEfSOmdbM1aByQ"
BABEL_CHANNEL = "ttt51"
MAX_TASK_ROUNDS = 40
PRIZE_BEAN = 3
DRAW_HOT = {80202, 80205}
DRAW_EMPTY = 80204
DRAW_END = 80200
HOT_RETRY = 3
HOT_WAIT_SECONDS = 5

FORM_APPID = {
    "apReportTaskPreInfo": "activities_platform",
    "inviteFissionBeforeHome": "activities_platform",
    "inviteFissionHome": "activities_platform",
    "inviteFissionPoll": "activities_platform",
    "inviteFissionDrawPrize": "activities_platform",
    "apTaskList": "activities_platform",
    "apsDoTask": "activities_platform",
}
H5ST_APPID = {
    "inviteFissionBeforeHome": "02f8d",
    "inviteFissionHome": "eb67b",
    "inviteFissionPoll": "b3f11",
    "inviteFissionDrawPrize": "c02c6",
    "apsDoTask": "54ed7",
}
DRAW_EXT = {
    "qdPageId": "MO-J2011-1",
    "mdClickId": "Babel_dev_other_FissionRed_ClickDraw",
}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务").strip()


def task_key(task: Dict[str, Any]) -> str:
    return str(task.get("id") or task_name(task))


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("taskLimitTimes"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def is_plain_browse(task: Dict[str, Any]) -> bool:
    if str(task.get("taskType") or "") != "BROWSE_CHANNEL":
        return False
    return task.get("timeLimitSwitch") in (0, "0")


def award_of(data: Dict[str, Any]) -> Tuple[int, int]:
    """完成结果里的京豆和抽奖次数。两边都有时只算 awardInfo。"""
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    beans = 0
    chances = 0
    rows = payload.get("awardInfo")
    if not isinstance(rows, list) or not rows:
        rows = payload.get("taskAwardResultVOS") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if as_int(row.get("prizeType")) == PRIZE_BEAN or str(row.get("prizeConfigName") or "") == "京豆":
                beans += as_int(row.get("amount"))
        return beans, chances
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("awardId") or "")
        if kind == "BEAN":
            beans += as_int(row.get("factAwardNum"))
        elif kind == "CHANCE_NUM":
            chances += as_int(row.get("factAwardNum"))
    return beans, chances


def finished_times(data: Dict[str, Any], fallback: int) -> int:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    return as_int(payload.get("userFinishedTimes"), fallback)


def print_award(title: str, beans: int, chances: int) -> None:
    if beans:
        print_gain(title, beans)
        return
    if chances:
        print(f"{title}：抽奖次数 x{chances}")
        return
    print(f"{title}：已完成")


class LotteryClient:
    """进首页、抽已有次数，再做不计时浏览，有次数再抽。"""

    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.red = carried_earnings()[1]
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, LOTTERY_PAGE, headless="接口会被判定为 403"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        t = str(int(time.time() * 1000))
        appid = FORM_APPID[function_id]
        if function_id in H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                t,
            )
        else:
            h5st = "null"
        extra = DRAW_EXT if function_id == "inviteFissionDrawPrize" else None
        form = ap_form(self, function_id, body, t, appid, h5st, LOTTERY_PAGE, ext_extra=extra)
        if function_id != "apTaskList":
            return form
        ordered = dict(form)
        tail = ordered.pop("cthr", None)
        ordered["imei"] = ""
        ordered["aid"] = ""
        ordered["openudid"] = self.openudid or self.uuid
        ordered["adid"] = ""
        if tail is not None:
            ordered["cthr"] = tail
        return ordered

    def call(self, function_id: str, body: Dict[str, Any], *, watch_hot: bool = True) -> Dict[str, Any]:
        return page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"https://api.m.jd.com/api?functionId={function_id}",
            lambda: self._form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
            watch_hot=watch_hot,
        )

    def enter(self) -> None:
        data = self.call("apReportTaskPreInfo", {"linkId": LINK_ID, "babelChannel": BABEL_CHANNEL})
        if not is_ok(data):
            print(f"首页进入：{message_of(data) or data.get('code') or '失败'}")

    def open_home(self) -> Dict[str, Any]:
        """inviter 留空。带上分享码就会顺手助力。"""
        self.call(
            "inviteFissionBeforeHome",
            {"linkId": LINK_ID, "isJdApp": True, "inviter": ""},
        )
        return self.read_home()

    def read_home(self) -> Dict[str, Any]:
        data = self.call("inviteFissionHome", {"linkId": LINK_ID, "inviter": ""})
        ensure_ok(data, "查询抽奖")
        info = data.get("data")
        return info if isinstance(info, dict) else {}

    def chances(self, info: Dict[str, Any]) -> int:
        return max(as_int(info.get("prizeNum")), 0)

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "apTaskList",
            {"linkId": LINK_ID, "queryType": 0, "channel": CHANNEL, "area": AREA},
        )
        ensure_ok(data, "获取任务列表")
        rows = data.get("data") or []
        if not isinstance(rows, list):
            raise ApiError(f"任务列表格式异常: {rows!r}")
        return [row for row in rows if isinstance(row, dict)]

    def task_pipe(self, task: Dict[str, Any]) -> Dict[str, Any]:
        pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        switch = pipe.get("timeLimitSwitch")
        if switch is None:
            switch = task.get("timeLimitSwitch")
        return {
            "taskType": pipe.get("taskType") or task.get("taskType") or "",
            "timeLimitSwitch": switch,
            "assignmentId": pipe.get("assignmentId") or "",
        }

    def poll(self) -> None:
        """抽之前先查一次。抓包里第一次抽中的前面有这个请求。"""
        data = self.call("inviteFissionPoll", {"linkId": LINK_ID})
        if not is_ok(data):
            print(f"抽奖次数查询：{data.get('errMsg') or message_of(data) or '失败'}")

    def draw_once(self) -> str:
        """返回 hot、stop、ok。火爆不换代理，次数有没有被扣由调用方看首页。"""
        self.poll()
        data = self.call(
            "inviteFissionDrawPrize",
            {"linkId": LINK_ID, "area": AREA},
            watch_hot=False,
        )
        code = as_int(data.get("code"), -1)
        if code in DRAW_HOT:
            return "hot"
        if code == DRAW_EMPTY:
            print("抽奖：抽奖次数用光啦")
            return "stop"
        if code == DRAW_END:
            print("抽奖：本场活动已经结束")
            return "stop"
        if not is_ok(data):
            print(f"抽奖：{data.get('errMsg') or message_of(data) or '失败'}")
            return "stop"
        prize = data.get("data") if isinstance(data.get("data"), dict) else {}
        amount = as_int(prize.get("amount"))
        name = str(prize.get("prizeConfigName") or "")
        desc = str(prize.get("prizeDesc") or "")
        if as_int(prize.get("prizeType")) == PRIZE_BEAN or "京豆" in name:
            self.beans += amount
            print_gain("抽奖", amount)
            return "ok"
        text = name or desc
        if "红包" in text:
            self.red += red_amount(text, prize.get("amount"))
        print(f"抽奖：{text}" if text else "抽奖：已完成")
        return "ok"

    def draw_all(self, info: Dict[str, Any]) -> None:
        left = self.chances(info)
        print(f"抽奖次数：{left}")
        hot_left = HOT_RETRY
        while left > 0:
            try:
                status = self.draw_once()
            except (ApiError, H5stError) as exc:
                print(f"抽奖：{exc}")
                return
            if status == "stop":
                return
            pause(2)
            info = self.read_home()
            now = self.chances(info)
            if status == "hot" and now >= left:
                hot_left -= 1
                if hot_left <= 0:
                    print("抽奖：连续火爆，剩下的次数这次不抽了")
                    return
                print(f"抽奖：次数还在，{HOT_WAIT_SECONDS} 秒后再试")
                pause(HOT_WAIT_SECONDS)
                continue
            if status == "hot":
                print("抽奖：已完成")
            hot_left = HOT_RETRY
            if now <= 0:
                return
            left = now

    def do_plain(self, task: Dict[str, Any], item_id: str) -> Dict[str, Any]:
        data = self.call(
            "apsDoTask",
            {
                "taskType": "BROWSE_CHANNEL",
                "taskId": task.get("id"),
                "channel": CHANNEL,
                "checkVersion": True,
                "linkId": LINK_ID,
                "pipeExt": self.task_pipe(task),
                "itemId": item_id,
            },
        )
        ensure_ok(data, "完成浏览")
        return data

    def do_tasks(self) -> None:
        noted = set()
        stalled = set()
        for _ in range(MAX_TASK_ROUNDS):
            chosen: Optional[Dict[str, Any]] = None
            title = ""
            for task in self.task_list():
                key = task_key(task)
                name = task_name(task)
                if not is_plain_browse(task):
                    if key not in noted and not task_done(task):
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
                title = titled("浏览", name)
                if task_done(task):
                    if key not in noted:
                        print(f"{title}：已完成")
                        noted.add(key)
                    continue
                if key in stalled:
                    continue
                chosen = task
                break
            if chosen is None:
                return
            key = task_key(chosen)
            before = as_int(chosen.get("taskDoTimes"))
            item_id = str(chosen.get("taskSourceUrl") or "").strip()
            if not item_id.startswith("http"):
                print(f"跳过 {task_name(chosen)}")
                stalled.add(key)
                continue
            try:
                data = self.do_plain(chosen, item_id)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，继续下一个: {title} -> {exc}")
                stalled.add(key)
                continue
            done = finished_times(data, before + 1)
            if done <= before:
                print(f"跳过 {task_name(chosen)}")
                stalled.add(key)
                continue
            beans, chances = award_of(data)
            self.beans += beans
            shown = title
            limit = task_limit(chosen)
            if limit > 1:
                shown = f"{title}({done}/{limit})"
            print_award(shown, beans, chances)

    def run(self) -> None:
        try:
            self.enter()
            info = self.open_home()
            try:
                self.draw_all(info)
                self.do_tasks()
                self.draw_all(self.read_home())
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，跳过该账号: {exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red:
                print(f"账号收益：红包🧧 x{money_text(self.red)}")
            save_script_earnings(self.cookie, self.beans, self.red)
            self.close()


class EquipSign(JxzyActivity):
    def __init__(self, cookie: str, pin: str):
        super().__init__(cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, open_venue=True)
        self.pin = pin
        self.share_id = ""

    def run(self, code: str = "", label: str = "") -> None:
        try:
            self.do_sign()
            self.remember()
            if code:
                self.assist_one(label or code, code)
            self.do_tasks()
        finally:
            _, red, water, harvest = carried_earnings()
            save_script_earnings(self.cookie, self.beans, red, water=water, harvest=harvest)
            self.close()

    def remember(self) -> None:
        data = self.call(
            "jxzy_active_querySign",
            {"source": "jxzy", "craftId": self.craft_id, "tttId": SHARE_TTT},
        )
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        task = info.get("helpTask") if isinstance(info.get("helpTask"), dict) else {}
        code = str(task.get("shareId") or "").strip()
        self.share_id = code
        if code:
            _live_codes[self.pin] = code
        from author_tasks import author_owner, report_aizb_code

        if author_owner(self.pin) and code:
            report_aizb_code(self.pin, code)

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

        note_author_assist("AI装备", self.pin, status, reason, code=author_code())


def run_one(cookie: str, pin: str, code: str = "", label: str = "") -> None:
    EquipSign(cookie, pin).run(code, label)
    LotteryClient(cookie).run()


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
        if author_open("AI装备", index == 1):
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
                lambda cookie=cookie, name=name, code=code, label=label: run_one(cookie, name, code, label),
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
