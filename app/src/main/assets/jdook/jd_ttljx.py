# -*- coding: utf-8 -*-
'''
new Env('天天领惊喜');
10 9 * * * jd_ttljx.py
版本：20261223
'''
"""
京东 App「新品」频道——天天领惊喜：每日签到 + 浏览/点击任务。

页面 https://pro.m.jd.com/mall/active/3ejBfFZtaQMQ4RYpBxHekmm9vyrs/index.html
babelChannel=ttt30，pageId=5830816，floorId=132914590。
appid=newtry，h5st appId=35fa0，workflowId=5b7b7ba0683542e3838798b04e2d8e92。

1. 任务列表 qryH5BabelFloors，数据在 floorResponse.132914590.providerData.data。
2. 签到/做任务/领奖统一走 luban_executeWorkflow。签到 action=0、completionFlag=true；
   签到后如果还能加送，再发一次 action=1、doReceiveRewards=1。
3. 浏览类任务按 ext.extraType 识别：
   shoppingActivity = 逛会场，itemId 取 shoppingActivity[].itemId；
   productsInfo = 逛商品，itemId 取 productsInfo[].itemId，jumpUrl 传 skuId。
   waitDuration>0 或 outerTaskType 为 7/8/9：先 action=1 领取，等 waitDuration+2 秒，
   再 action=0、completionFlag=true 完成。交早了返回 110，补等几秒重试一次。
   其余（outerTaskType=3、waitDuration=0）直接 action=0 完成。
   次数没做满就重新拉列表，取 status=1 的下一条入口继续。
4. 跳过名称含「小组件」「视频」的任务，以及没有 shoppingActivity/productsInfo 明细的项。
5. 奖励在响应顶层 rewardsInfo.successRewards：key "3" 京豆(quantity)、"4" 红包(discount)、
   "8" 优惠券(quota)。subCode：完成 0，领取成功 1，已完成 103/104，浏览时间不足 110。

账号从 JD_COOKIE 读取。签名和请求都从活动页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, compact, money_text
from task_interact import InteractClient

ACTIVITY_ID = "3ejBfFZtaQMQ4RYpBxHekmm9vyrs"
PAGE_ID = "5830816"
FLOOR_ID = "132914590"
CHANNEL = "ttt30"
APPID = "newtry"
H5ST_APP = "35fa0"
AREA = "12_978_4459_36521"
WORKFLOW = "5b7b7ba0683542e3838798b04e2d8e92"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + ACTIVITY_ID
    + "/index.html?mTabId="
    + ACTIVITY_ID
    + "&babelChannel="
    + CHANNEL
    + "&has_native=0&topOfHomePage=1"
)
API = "https://api.m.jd.com/"

BROWSE_EXTRA_SECONDS = 2
SHORT_WAIT_RETRY_SECONDS = 3
COUNTDOWN_OUTER = (7, 8, 9)
MAX_TASK_ROUNDS = 30
SKIP_WORDS = ("小组件", "视频")


class TtljxClient(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.tasks: List[Dict[str, Any]] = []

    def _query(self, function_id: str, stamp: str) -> Dict[str, str]:
        return {
            "area": AREA,
            "clientVersion": self.profile.client_version,
            "client": self.client,
            "loginType": "2",
            "t": stamp,
            "appid": APPID,
            "xAPIClientLanguage": "zh_CN",
            "functionId": function_id,
            "uuid": self.uuid,
            "d_model": self.profile.d_model,
            "d_brand": self.profile.d_brand,
            "model": self.profile.d_model,
            "osVersion": self.profile.os_version,
        }

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            body_text = compact(body)
            form = {
                "body": body_text,
                "h5st": bridge.sign(
                    function_id,
                    body_text,
                    H5ST_APP,
                    APPID,
                    self.client,
                    self.profile.client_version,
                    stamp,
                ),
                "x-api-eid-token": self.eid_token,
            }
            return page_send(bridge, API + "?" + urlencode(self._query(function_id, stamp)), form, self.cookie)

        data = request_json(function_id, send, 2, zero_retry=False)
        check_top(data)
        return data

    def floor(self) -> Dict[str, Any]:
        data = self.call(
            "qryH5BabelFloors",
            {
                "activityId": ACTIVITY_ID,
                "pageId": PAGE_ID,
                "queryFloorsParam": {
                    "floorParams": {FLOOR_ID: {"channel": CHANNEL, "showTask": "1"}},
                    "type": 2,
                },
            },
        )
        payload = (((data.get("floorResponse") or {}).get(FLOOR_ID) or {}).get("providerData") or {}).get("data")
        if not isinstance(payload, dict) or not payload:
            raise ApiError("活动页没有返回任务数据，Cookie 可能已失效", payload=data)
        return payload

    def execute(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self.call("luban_executeWorkflow", body)

    def run(self) -> None:
        try:
            payload = self.floor()
            self.sign(payload)
            self.refresh()
            tasks = self.tasks
            pending = [task for task in tasks if not skipped(task) and not task_done(task)]
            print(f"天天领惊喜：任务 {len(tasks)} 个，待做 {len(pending)} 个")
            for task in pending:
                assignment_id = str(task.get("encryptAssignmentId") or "")
                if not assignment_id:
                    continue
                try:
                    self.do_browse(assignment_id)
                except (ApiError, H5stError) as exc:
                    print(f"{task_name(task)} 失败：{exc}")
            left = [task for task in self.tasks if not skipped(task) and not task_done(task)]
            if left:
                print("天天领惊喜：还有未完成任务 " + "、".join(task_name(task) for task in left[:8]))
            else:
                print("天天领惊喜：任务已全部处理")
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red_packets:
                print(f"账号收益：红包🧧 x{money_text(self.red_packets)}")
        finally:
            save_script_earnings(self.cookie, self.beans, self.red_packets)
            self.close()

    def refresh(self) -> None:
        payload = self.floor()
        rows = ((payload.get("assignments") or {}).get("assignmentList") or [])
        self.tasks = [row for row in rows if isinstance(row, dict)]

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def sign(self, payload: Dict[str, Any]) -> None:
        task = payload.get("signInTask") or {}
        if not isinstance(task, dict) or not task:
            print("签到：活动页没有签到任务")
            return
        sign1 = (task.get("ext") or {}).get("sign1") or {}
        if not isinstance(sign1, dict):
            sign1 = {}
        if sign_done(task):
            print("签到：今日已完成")
            return
        item_id = str(sign1.get("itemId") or "1")
        interact_num = as_int(task.get("completionCnt"))
        umc = {
            "userVisitTag": "1",
            "signDays": str(as_int(sign1.get("continueSignDay"))),
        }
        body = {
            "workflowId": WORKFLOW,
            "action": 0,
            "completionFlag": True,
            "encAid": str(task.get("encryptAssignmentId") or ""),
            "itemId": item_id,
            "interactNum": interact_num,
            "umcExtMapStr": umc,
        }
        res = self.execute(body)
        sub = sub_code(res)
        if sub == "0":
            self.note("签到 天天领红包", res)
            self.sign_extra(task, res, item_id, interact_num, umc)
        elif sub in ("103", "104"):
            print("签到：今日已完成")
        else:
            print(f"签到：{res.get('msg') or '失败 subCode=' + sub}")

    def sign_extra(
        self,
        task: Dict[str, Any],
        res: Dict[str, Any],
        item_id: str,
        interact_num: int,
        umc: Dict[str, str],
    ) -> None:
        info = res.get("assignmentInfo") if isinstance(res.get("assignmentInfo"), dict) else {}
        can_add = (
            as_int(info.get("canAddReceiveTimes")) == 1
            or as_int(res.get("canReceiveTimes")) > 0
            or as_int(info.get("canReceiveTimes")) > 0
            or bool(res.get("hasManualReward"))
            or bool(info.get("hasManualReward"))
        )
        if not can_add:
            return
        try:
            data = self.execute(
                {
                    "workflowId": WORKFLOW,
                    "action": 1,
                    "encAid": str(task.get("encryptAssignmentId") or ""),
                    "itemId": item_id,
                    "doReceiveRewards": 1,
                    "interactNum": interact_num,
                    "umcExtMapStr": umc,
                }
            )
            sub = sub_code(data)
            if sub == "0":
                self.note("签到加送", data)
            elif sub in ("103", "104"):
                print("签到加送：已完成")
            else:
                print(f"签到加送：{data.get('msg') or '失败 subCode=' + sub}")
        except (ApiError, H5stError) as exc:
            print(f"签到加送失败：{exc}")

    def do_browse(self, assignment_id: str) -> None:
        for _ in range(MAX_TASK_ROUNDS):
            task = self.find(assignment_id)
            if not task or skipped(task) or task_done(task):
                return
            ext = task.get("ext") or {}
            kind = str(ext.get("extraType") or "")
            item = pending_item(task, kind)
            title = progress_title(task_name(task), task)
            if not item:
                print(f"{title}：没有可做的入口")
                return
            before = as_int(task.get("completionCnt"))
            data = self.finish_browse(task, assignment_id, item, kind)
            if data is None:
                return
            sub = sub_code(data)
            if sub in ("0", "103", "104"):
                if sub == "0":
                    self.note(title, data)
                else:
                    print(f"{title}：已完成")
            self.refresh()
            fresh = self.find(assignment_id)
            if not fresh:
                return
            if task_done(fresh):
                return
            if as_int(fresh.get("completionCnt")) <= before:
                print(f"{title}：提交成功但进度未增加，先跳过")
                return

    def finish_browse(
        self,
        task: Dict[str, Any],
        assignment_id: str,
        item: Dict[str, Any],
        kind: str,
    ) -> Optional[Dict[str, Any]]:
        ext = task.get("ext") or {}
        wait = max(as_int(ext.get("waitDuration")), 0)
        outer = as_int(ext.get("outerTaskType"), -1)
        countdown = wait > 0 or outer in COUNTDOWN_OUTER
        title = progress_title(task_name(task), task)
        if countdown:
            receive_body = self.browse_body(task, assignment_id, item, kind, 1)
            started = self.execute(receive_body)
            sub = sub_code(started)
            if sub == "0":
                return started
            if sub in ("103", "104"):
                return started
            if sub not in ("1", "2"):
                print(f"{title}：领取失败 {started.get('msg') or 'subCode=' + sub}")
                return None
            seconds = max(wait, 1) + BROWSE_EXTRA_SECONDS
            print(f"{title}：等待 {seconds} 秒")
            pause(seconds)
        body = self.browse_body(task, assignment_id, item, kind, 0)
        data = self.execute(body)
        sub = sub_code(data)
        if sub == "110" or "浏览时间不足" in str(data.get("msg") or ""):
            print(f"{title}：浏览时间不足，补等 {SHORT_WAIT_RETRY_SECONDS} 秒重试")
            pause(SHORT_WAIT_RETRY_SECONDS)
            data = self.execute(body)
            sub = sub_code(data)
            if sub == "110" or "浏览时间不足" in str(data.get("msg") or ""):
                print(f"{title}：仍然提示浏览时间不足")
                return None
        if sub not in ("0", "103", "104"):
            print(f"{title}：{data.get('msg') or '失败 subCode=' + sub}")
            return None
        return data

    def browse_body(
        self,
        task: Dict[str, Any],
        assignment_id: str,
        item: Dict[str, Any],
        kind: str,
        action: int,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "workflowId": WORKFLOW,
            "action": action,
            "encAid": assignment_id,
            "interactNum": as_int(task.get("completionCnt")),
            "itemId": str(item.get("itemId") or ""),
        }
        if action == 0:
            body["completionFlag"] = True
        jump = jump_url(item, kind)
        if jump:
            body["jumpUrl"] = jump
        return body

    def note(self, title: str, data: Dict[str, Any]) -> None:
        beans, cash, coupon = reward_totals(data)
        if beans or cash:
            self.gain(title, beans, cash)
            if coupon:
                print(f"{title}：优惠券🎟️ x{money_text(coupon)}")
        elif coupon:
            print(f"{title}：优惠券🎟️ x{money_text(coupon)}")
        else:
            self.gain(title, 0, 0)


def check_top(data: Dict[str, Any]) -> None:
    code = data.get("code")
    if code is None:
        return
    text = str(code)
    if text in ("0", "200"):
        return
    message = str(data.get("message") or data.get("msg") or "")
    if text in ("3", "13") or "未登录" in message:
        raise ApiError(f"未登录: {message or text}", code, data)
    raise ApiError(f"接口失败: code={text} msg={message}", code, data)


def sub_code(data: Dict[str, Any]) -> str:
    value = data.get("subCode")
    return "" if value is None else str(value)


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("assignmentName") or "任务").strip() or "任务"


def skipped(task: Dict[str, Any]) -> bool:
    name = task_name(task)
    if any(word in name for word in SKIP_WORDS):
        return True
    ext = task.get("ext") or {}
    return str(ext.get("extraType") or "") not in ("shoppingActivity", "productsInfo")


def task_done(task: Dict[str, Any]) -> bool:
    limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
    return bool(task.get("completionFlag")) or as_int(task.get("completionCnt")) >= limit


def sign_done(task: Dict[str, Any]) -> bool:
    if task.get("completionFlag"):
        return True
    sign1 = (task.get("ext") or {}).get("sign1") or {}
    return isinstance(sign1, dict) and as_int(sign1.get("status")) == 2


def pending_item(task: Dict[str, Any], kind: str) -> Optional[Dict[str, Any]]:
    ext = task.get("ext") or {}
    key = "shoppingActivity" if kind == "shoppingActivity" else "productsInfo" if kind == "productsInfo" else ""
    if not key:
        return None
    rows = ext.get(key) or []
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not row.get("itemId"):
            continue
        if as_int(row.get("status"), 1) == 1:
            return row
    return None


def jump_url(item: Dict[str, Any], kind: str) -> str:
    if kind == "productsInfo":
        return str(item.get("skuId") or "")
    if kind == "shoppingActivity":
        url = str(item.get("url") or "")
        if url and not re.search(r"openapp", url, re.IGNORECASE):
            return url
    return ""


def progress_title(name: str, task: Dict[str, Any]) -> str:
    limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
    if limit <= 1:
        return name
    current = as_int(task.get("completionCnt"))
    current = min(max(current + 1, 1), limit)
    return f"{name}({current}/{limit})"


def _reward_rows(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        return [value]
    return []


def _amount(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def reward_totals(data: Dict[str, Any]) -> Tuple[int, float, float]:
    info = data.get("rewardsInfo") if isinstance(data.get("rewardsInfo"), dict) else {}
    rewards = info.get("successRewards") if isinstance(info.get("successRewards"), dict) else {}
    beans = 0
    for row in _reward_rows(rewards.get("3")):
        beans += as_int(row.get("quantity"))
    cash = sum(_amount(row.get("discount")) for row in _reward_rows(rewards.get("4")))
    coupon = sum(_amount(row.get("quota")) for row in _reward_rows(rewards.get("8")))
    return beans, round(cash, 2), round(coupon, 2)


def main() -> None:
    run_main(
        lambda cookie: TtljxClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="脚本由@z8579532z提供",
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
