# -*- coding: utf-8 -*-
'''
new Env('滑雪季');
22 10 * * * jd_hxj.py
版本：20261221
'''
"""
燃冬滑雪季：做浏览任务，抽奖，再按助力码助力。

数据来自 Fiddler 抓包 滑雪季.har（2026-12-21）。
页面 https://pro.m.jd.com/mall/active/371F9rRtb6Qdnz8wLK1TjQnxDfhL/index.html
babelChannel=ttt154。业务 appid=NewDepartmentStore，activityCode=star_sport。
这次抓包里的接口没有 h5st。

1. 首页      dss_dap_star_get_user_daily_stat
   自己的助力码是任务「邀请助力」的 ext2，分享链接上的参数是 inviteId。
2. 助力      dss_dap_star_user_finish_task  taskCode=6
   ext2 是对方助力码。分享链接上的 utm_term 放 ext1。
3. 领取浏览  dss_dap_star_user_claim_task
4. 完成任务  dss_dap_star_user_finish_task
   浏览商品、浏览店铺、浏览会场先领取，等 ext4 秒再多等 2 秒后完成。
   店铺入会默认不做。HXJ_JOIN=1 时，还不是会员就先开卡，再完成。
   下单支付不做。
5. 抽奖      dss_dap_star_user_draw_lottery
   次数看 lotteryTimesUnused。lotteryRecord 为空是没抽中。

作者的助力码由服务器下发。第一个号助力作者，后面的号助力第一个号，再按 HXJ_ASSIST_PRIORITY、HXJ_ASSIST_CODE。
HXJ_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。HXJ_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 10 次。
助力码按 pt_pin 写在 cache/hxj_invite.json，已有的不覆盖。不助力自己。助力没成功也继续做任务和抽奖。
只累计京豆。抽奖没出京豆打印已完成。单个任务失败继续下一个。
请求从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    check_login,
    note_run,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, compact
from task_farm import assist_limit, assist_priority, load_invite_cache, note_invite_code, warn_missing_priority
from task_interact import InteractClient

API = "https://api.m.jd.com/api"
PAGE = "https://pro.m.jd.com/mall/active/371F9rRtb6Qdnz8wLK1TjQnxDfhL/index.html?babelChannel=ttt154"
APPID = "NewDepartmentStore"
ACTIVITY_CODE = "star_sport"
ACTIVITY = "滑雪季"
INVITE_CACHE = os.path.join("cache", "hxj_invite.json")
DEFAULT_ASSIST_TIMES = 10
BROWSE_EXTRA_SECONDS = 2
JOIN_CHANNEL = "80316463"
MAX_DRAWS = 30
TYPE_BROWSE_SKU = 10
TYPE_BROWSE_SHOP = 11
TYPE_JOIN = 8
TYPE_BROWSE_VENUE = 6
TYPE_INVITE = 7
CODE_INVITE = 6

_assisted: Dict[str, int] = {}


def join_enabled() -> bool:
    return os.environ.get("HXJ_JOIN", "").strip() == "1"


def times_limit() -> int:
    return assist_limit("HXJ_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def direct_codes() -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 inviteId。"""
    raw = os.environ.get("HXJ_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"inviteId=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and "inviteId=" not in text.lower():
            add(text)
    return codes


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力作者，后面的号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = cache.get(pin, "")

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        if not code or code in seen or (own and code == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("作者", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, cache.get(first_pin, ""))
    for priority in assist_priority("HXJ_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


def task_config(task: Dict[str, Any]) -> Dict[str, Any]:
    cfg = task.get("taskConfig")
    return cfg if isinstance(cfg, dict) else {}


def task_type(task: Dict[str, Any]) -> int:
    return as_int(task_config(task).get("type"), -1)


def task_code(task: Dict[str, Any]) -> int:
    return as_int(task_config(task).get("code"), 0)


def task_name(task: Dict[str, Any]) -> str:
    return str(task_config(task).get("name") or "任务").strip()


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task_config(task).get("dailyLimit"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("finished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def invite_code_of(tasks: List[Dict[str, Any]]) -> str:
    for task in tasks:
        cfg = task_config(task)
        if as_int(cfg.get("code")) == CODE_INVITE or as_int(cfg.get("type")) == TYPE_INVITE:
            return str(cfg.get("ext2") or cfg.get("jumpUrl") or "").strip()
    return ""


def lottery_beans(data: Dict[str, Any]) -> int:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = payload.get("lotteryRecord")
    if not isinstance(rows, list):
        return 0
    total = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("rewardName") or row.get("prizeName") or row.get("awardName") or "")
        if name != "京豆" and "京豆" not in name:
            continue
        total += as_int(row.get("quantity") or row.get("beanNum") or row.get("amount") or row.get("prizeValue"))
    return total


class SkiClient(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.bridge()
        self.stat: Dict[str, Any] = {}
        self.tasks: List[Dict[str, Any]] = []
        self.invite = ""

    def call(self, function_id: str, body: Dict[str, Any], *, claim: bool = False) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self.bridge()
            form = {
                "appid": APPID,
                "functionId": function_id,
                "body": compact(body),
            }
            if claim:
                form["client"] = self.client
                form["clientVersion"] = self.profile.client_version
            return page_send(bridge, API, form, self.cookie, method="GET")

        return request_json(function_id, send, self.retries, zero_retry=False)

    def refresh(self) -> Dict[str, Any]:
        data = self.call("dss_dap_star_get_user_daily_stat", {"activityCode": ACTIVITY_CODE})
        self._raise_if_failed(data, "获取任务")
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        stat = payload.get("userTodayStat") if isinstance(payload.get("userTodayStat"), dict) else {}
        tasks = stat.get("tasks") if isinstance(stat.get("tasks"), list) else []
        self.stat = stat
        self.tasks = [row for row in tasks if isinstance(row, dict)]
        self.invite = invite_code_of(self.tasks)
        return stat

    def find_type(self, kind: int) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if task_type(task) == kind:
                return task
        return None

    def unused(self) -> int:
        return as_int(self.stat.get("lotteryTimesUnused"))

    def finish_body(self, task: Dict[str, Any]) -> Dict[str, Any]:
        cfg = task_config(task)
        body: Dict[str, Any] = {
            "activityCode": ACTIVITY_CODE,
            "taskCode": as_int(cfg.get("code")),
            "itemId": str(cfg.get("itemId") or ""),
        }
        for key in ("ext1", "ext2", "ext3", "ext4"):
            value = cfg.get(key)
            if value not in (None, ""):
                body[key] = str(value)
        return body

    def run(self, pairs: List[Tuple[str, str]]) -> None:
        try:
            self.refresh()
            if self.invite:
                note_invite_code(INVITE_CACHE, self.profile.pt_pin, self.invite)
            self.assist_many(pairs)
            self.draw_all()
            self.do_tasks()
            self.draw_all()
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "作者":
            return
        from author_tasks import note_author_assist

        note_author_assist(ACTIVITY, self.profile.pt_pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if assist_full(code):
                continue
            if self.invite and code == self.invite:
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                status, message = self.assist_one(code)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                print(f"助力 {label}：已完成")
                self._note_author(label, "ok", "已完成")
                continue
            if status == "full":
                note_assist_full(code)
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)

    def assist_one(self, code: str) -> Tuple[str, str]:
        data = self.call(
            "dss_dap_star_user_finish_task",
            {"activityCode": ACTIVITY_CODE, "taskCode": CODE_INVITE, "ext2": code},
        )
        ok, message = self._result(data)
        if ok:
            return "ok", "已完成"
        if any(word in message for word in ("足够", "上限", "次数已", "已达")):
            return "full", message
        if any(word in message for word in ("已经", "已助力", "助力过")):
            return "done", message
        return "fail", message or "没有记上"

    def draw_all(self) -> None:
        self.refresh()
        for _ in range(MAX_DRAWS):
            left = self.unused()
            if left <= 0:
                return
            try:
                data = self.call("dss_dap_star_user_draw_lottery", {"activityCode": ACTIVITY_CODE})
            except (ApiError, H5stError) as exc:
                print(f"抽奖 失败：{exc}")
                return
            ok, message = self._result(data)
            if not ok:
                print(f"抽奖 失败：{message or '没有结果'}")
                return
            beans = lottery_beans(data)
            self.gain("抽奖", beans)
            self.refresh()
            if self.unused() >= left:
                return

    def do_tasks(self) -> None:
        self.do_browse(TYPE_BROWSE_SKU)
        self.do_browse(TYPE_BROWSE_SHOP)
        if join_enabled():
            self.do_join()
        self.do_browse(TYPE_BROWSE_VENUE)

    def do_browse(self, kind: int) -> None:
        for _ in range(12):
            task = self.find_type(kind)
            if not task or task_done(task):
                return
            name = task_name(task)
            title = self._progress(name, task)
            cfg = task_config(task)
            item_id = str(cfg.get("itemId") or "")
            wait = max(as_int(cfg.get("ext4"), 5), 1) + BROWSE_EXTRA_SECONDS
            try:
                claimed = self.call(
                    "dss_dap_star_user_claim_task",
                    {"activityCode": ACTIVITY_CODE, "taskCode": task_code(task), "itemId": item_id},
                    claim=True,
                )
                ok, message = self._result(claimed)
                if not ok:
                    print(f"浏览 {title} 失败：{message or '领取失败'}")
                    return
                pause(wait)
                finished = self.call("dss_dap_star_user_finish_task", self.finish_body(task))
                ok, message = self._result(finished)
                if not ok and "时间" in message:
                    pause(BROWSE_EXTRA_SECONDS)
                    finished = self.call("dss_dap_star_user_finish_task", self.finish_body(task))
                    ok, message = self._result(finished)
            except (ApiError, H5stError) as exc:
                print(f"浏览 {title} 失败：{exc}")
                return
            if not ok:
                print(f"浏览 {title} 失败：{message or '没有完成'}")
                return
            print(f"浏览 {title}：已完成")
            before = as_int(task.get("taskDoTimes"))
            self.refresh()
            fresh = self.find_type(kind)
            if not fresh or as_int(fresh.get("taskDoTimes")) <= before:
                return

    def do_join(self) -> None:
        for _ in range(8):
            task = self.find_type(TYPE_JOIN)
            if not task or task_done(task):
                return
            name = str(task_config(task).get("ext1") or task_name(task))
            title = self._progress(name, task)
            try:
                finished = self.call("dss_dap_star_user_finish_task", self.finish_body(task))
                ok, message = self._result(finished)
                if not ok:
                    if not self._join_shop(task):
                        print(f"入会 {title} 失败：{message or '没有完成'}")
                        return
                    self.bridge().goto(PAGE, "371F9rRtb6Qdnz8wLK1TjQnxDfhL")
                    finished = self.call("dss_dap_star_user_finish_task", self.finish_body(task))
                    ok, message = self._result(finished)
            except (ApiError, H5stError) as exc:
                print(f"入会 {title} 失败：{exc}")
                return
            if not ok:
                print(f"入会 {title} 失败：{message or '没有完成'}")
                return
            print(f"入会 {title}：已完成")
            before = as_int(task.get("taskDoTimes"))
            self.refresh()
            fresh = self.find_type(TYPE_JOIN)
            if not fresh or as_int(fresh.get("taskDoTimes")) <= before:
                return

    def _join_shop(self, task: Dict[str, Any]) -> bool:
        cfg = task_config(task)
        vender_id = str(cfg.get("ext2") or "").strip()
        shop_id = str(cfg.get("ext3") or "").strip()
        if not vender_id or not shop_id:
            jump = str(cfg.get("jumpUrl") or "")
            parts = [part.strip() for part in jump.split(",") if part.strip()]
            if len(parts) >= 2:
                vender_id, shop_id = parts[0], parts[1]
        if not shop_id or not vender_id:
            print("入会：没有店铺号")
            return False
        from CommonUtils import open_card

        try:
            joined, note = open_card(
                self,
                {"shop_id": shop_id, "vender_id": vender_id, "channel": JOIN_CHANNEL},
            )
        except (ApiError, H5stError) as exc:
            print(f"入会 {shop_id} 失败：{exc}")
            return False
        if joined:
            print(f"入会 {shop_id}：{note or '已完成'}")
            return True
        print(f"入会 {shop_id} 失败：{note or '加入会员失败'}")
        return False

    @staticmethod
    def _progress(name: str, task: Dict[str, Any]) -> str:
        limit = task_limit(task)
        if limit <= 1:
            return name
        current = as_int(task.get("taskDoTimes")) + 1
        if current > limit:
            current = limit
        return f"{name}({current}/{limit})"

    @staticmethod
    def _result(data: Dict[str, Any]) -> Tuple[bool, str]:
        code = data.get("code")
        message = str(data.get("msg") or data.get("message") or "")
        if str(code) in ("200", "0") and data.get("success") is not False:
            return True, message
        return False, message or f"code={code}"

    @staticmethod
    def _raise_if_failed(data: Dict[str, Any], action: str) -> None:
        code = data.get("code")
        if str(code) not in ("200", "0") or data.get("success") is False:
            message = data.get("msg") or data.get("message") or "未知错误"
            raise ApiError(f"{action}失败: code={code} msg={message}", code, data)


def main() -> None:
    notify(
        "第一个号助力作者，后面的号助力第一个号",
        "环境变量 HXJ_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 10 次。",
        "环境变量 HXJ_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在作者或第一个号后面。",
        "环境变量 HXJ_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 inviteId 的分享链接。排在优先 pin 之后。",
        "环境变量 HXJ_JOIN：设为 1 时做店铺入会。不填则不做。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    warn_missing_priority(assist_priority("HXJ_ASSIST_PRIORITY"), INVITE_CACHE)
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > 1 and not missed_first and not load_invite_cache(INVITE_CACHE).get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        from author_tasks import author_open

        pairs = assist_targets(name, author_open(ACTIVITY, index == 1), first_pin)
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if pairs:
            shown = "、".join(label for label, _code in pairs)
            print(f"助力顺序：{shown}（每个助力码最多被助力{times_limit()}次）")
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
                lambda cookie=cookie, pairs=pairs: SkiClient(cookie).run(pairs),
                retry_reason="准备重试该账号",
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        note_run("fail", f"{failed}/{total} 个账号失败", failed, total)
        raise ApiError(f"{failed}/{total} 个账号失败")
    note_run("ok", failed=failed, total=total)


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
