# -*- coding: utf-8 -*-
'''
new Env('天天试好运');
25 9 * * * jd_ttshy.py
版本：20261223
'''
"""
京东 App「特价 → 试用领取 → 天天试好运」每日任务：浏览页面/会场领京豆。

页面 https://pro.m.jd.com/mall/active/2E9J9XBgeS485AUqQQ8KYQVkvWiM/index.html
babelChannel=ttt1，appid=newtry，h5st appId=35fa0。

1. 任务列表 common_task_list，请求体 channelId=22、ext.queryReceiveTimes=0、extMap.sceneType=2，
   数据在 data.result.taskInfo.taskList。
2. 浏览类任务 assignmentType=1，浏览入口在 ext.shoppingActivity[]（itemId/url）。
   waitDuration>0 或 outerTaskType 为 7/8/9：先 common_do_task actionType=1 领取，
   等 waitDuration+2 秒，再 actionType=0 完成；outerTaskType=9 领取时 ext.jumpUrl 传会场 url，
   7/8 传 itemId。完成时 canReceiveTimes>0 才带 doReceiveRewards=1。
   交早了返回 110「浏览时间不足」，重新领取再等一轮。
3. 任务状态：canReceiveTimes>0 待领(2)，completionFlag=true 已完成(3)，timeStatus=1 待做(1)。
4. 跳过「小组件」「视频」和非浏览类任务（入口访问/小组件需 App 原生能力，不在这里处理）。
5. 奖励在 data.result.assignmentResult.rewardsInfo.successRewards：key "3"/"13" 京豆(quantity)，
   "4" 红包(discount)，"8" 优惠券(quota)。
   bizCode：0 成功，1/2 领取成功，100 已领取，103/104 已完成，110 浏览时间不足。

账号从 JD_COOKIE 读取。签名和请求都从活动页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, assignment_of, compact, money_text, task_done
from task_interact import (
    ACTION_RECEIVE,
    InteractClient,
    ShoppingBrowse,
    SUB_COMPLETED,
    SUB_DONE,
)

ACTIVITY_ID = "2E9J9XBgeS485AUqQQ8KYQVkvWiM"
CHANNEL = "ttt1"
APPID = "newtry"
H5ST_APP = "35fa0"
AREA = "12_978_4459_36521"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + ACTIVITY_ID
    + "/index.html?mTabId="
    + ACTIVITY_ID
    + "&babelChannel="
    + CHANNEL
    + "&has_native=0"
)
API = "https://api.m.jd.com/"

LIST_BODY = {"channelId": "22", "ext": {"queryReceiveTimes": 0}, "extMap": {"sceneType": 2}}
SKIP_WORDS = ("小组件", "视频")


class TtshyClient(InteractClient, ShoppingBrowse):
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

    def refresh(self) -> None:
        data = self.call("common_task_list", LIST_BODY)
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        biz = inner.get("bizCode")
        if biz is not None and as_int(biz) != 0:
            message = str(inner.get("bizMsg") or "任务列表失败")
            raise ApiError(f"任务列表失败: {message}", biz, data)
        result = inner.get("result") if isinstance(inner.get("result"), dict) else {}
        task_info = result.get("taskInfo") if isinstance(result.get("taskInfo"), dict) else {}
        rows = task_info.get("taskList") or []
        self.tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        self.refresh()
        return self.find(assignment_id)

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        task = self.find(assignment_id) or {}
        item_id = str(item.get("itemId") or "")
        if action == ACTION_RECEIVE:
            jump = str(item.get("url") or "") if outer == 9 else item_id
            body: Dict[str, Any] = {
                "channelId": "22",
                "itemId": item_id,
                "assignmentId": assignment_id,
                "actionType": 1,
                "ext": {"jumpUrl": jump},
            }
        else:
            can_receive = as_int(task.get("canReceiveTimes"))
            body = {
                "channelId": "22",
                "itemId": item_id,
                "assignmentId": assignment_id,
                "actionType": 0,
                "ext": {"doReceiveRewards": 1 if can_receive > 0 else None},
            }
        data = self.call("common_do_task", body)
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        biz = as_int(inner.get("bizCode"), -1)
        if biz == 0:
            result = assignment_of(data)
            if isinstance(result, dict) and not result.get("subCode"):
                result["subCode"] = "1" if action == ACTION_RECEIVE else "0"
        return data

    def browse_view(self, data: Dict[str, Any]) -> Tuple[int, str, Dict[str, Any]]:
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        biz = as_int(inner.get("bizCode"), -1)
        msg = str(inner.get("bizMsg") or data.get("message") or data.get("msg") or "")
        result = dict(assignment_of(data))
        if biz in (100,):
            result["subCode"] = "2"
            result["msg"] = msg or "已领取"
            return 0, result["msg"], result
        if biz in (103, 104):
            result["subCode"] = SUB_COMPLETED
            result["msg"] = msg or "任务已完成"
            return 0, result["msg"], result
        if biz == 110:
            result["msg"] = msg or "浏览时间不足"
            return 110, result["msg"], result
        if biz == 0:
            if result.get("subCode") is None:
                result["subCode"] = SUB_DONE
            if msg:
                result.setdefault("msg", msg)
            return 0, msg, result
        result["msg"] = msg or f"bizCode={biz}"
        return biz if biz >= 0 else -1, result["msg"], result

    def browse_short(self, code: int, result: Dict[str, Any]) -> bool:
        text = str(result.get("msg") or "")
        return code in (107, 110) or "浏览时间不足" in text or "未领取" in text

    def report(self, title: str, result: Dict[str, Any]) -> None:
        beans, cash, coupon = reward_totals(result)
        if beans or cash:
            self.gain(title, beans, cash)
            if coupon:
                print(f"{title}：优惠券🎟️ x{money_text(coupon)}")
        elif coupon:
            print(f"{title}：优惠券🎟️ x{money_text(coupon)}")
        else:
            self.gain(title, 0, 0)

    def run(self) -> None:
        try:
            self.refresh()
            tasks = self.tasks
            ignored = [task for task in tasks if skipped(task)]
            visible = [task for task in tasks if not skipped(task)]
            pending = [task for task in visible if not task_done(task)]
            print(f"天天试好运：任务 {len(tasks)} 个（浏览类 {len(visible)} 个），待做 {len(pending)} 个")
            if ignored:
                left_ignored = [task_name(task) for task in ignored if not task_done(task)]
                if left_ignored:
                    print("天天试好运：跳过不支持的任务 " + "、".join(left_ignored[:8]))
            for task in pending:
                assignment_id = str(task.get("encryptAssignmentId") or "")
                if not assignment_id:
                    continue
                try:
                    self.browse(task)
                except (ApiError, H5stError) as exc:
                    print(f"{task_name(task)} 失败：{exc}")
            self.refresh()
            left = [task for task in self.tasks if not skipped(task) and not task_done(task)]
            if left:
                print("天天试好运：还有未完成任务 " + "、".join(task_name(task) for task in left[:8]))
            else:
                print("天天试好运：任务已全部处理")
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red_packets:
                print(f"账号收益：红包🧧 x{money_text(self.red_packets)}")
        finally:
            save_script_earnings(self.cookie, self.beans, self.red_packets)
            self.close()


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


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("assignmentName") or "任务").strip() or "任务"


def skipped(task: Dict[str, Any]) -> bool:
    if as_int(task.get("assignmentType"), -1) != 1:
        return True
    name = task_name(task)
    return any(word in name for word in SKIP_WORDS)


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


def reward_totals(result: Dict[str, Any]) -> Tuple[int, float, float]:
    info = result.get("rewardsInfo") if isinstance(result.get("rewardsInfo"), dict) else {}
    rewards = info.get("successRewards") if isinstance(info.get("successRewards"), dict) else {}
    beans = 0
    for row in _reward_rows(rewards.get("3")):
        beans += as_int(row.get("quantity"))
    if beans <= 0:
        for row in _reward_rows(rewards.get("13")):
            beans += as_int(row.get("quantity"))
    cash = sum(_amount(row.get("discount")) for row in _reward_rows(rewards.get("4")))
    coupon = sum(_amount(row.get("quota")) for row in _reward_rows(rewards.get("8")))
    return beans, round(cash, 2), round(coupon, 2)


def main() -> None:
    run_main(
        lambda cookie: TtshyClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="脚本由@z8579532z提供",
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
