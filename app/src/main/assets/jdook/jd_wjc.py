# -*- coding: utf-8 -*-
'''
new Env('五金城');
18 8 * * * jd_wjc.py
版本：20261225
'''
"""
五金城签到和浏览领京豆。

数据来自 抓包/五金城.har（2026-12-25）。
页面 https://pro.m.jd.com/mall/active/4RYbb8NtVAegmT35SuM2N3KKYLWt/index.html
任务楼层 styleId=00043621，moduleId=134679271。appid=i-home_fe，h5st appId=3c653。

1. 任务列表  bom_queryInteractiveInfo          不签 h5st，POST client.action
2. 签到      bom_doInteractiveAssignment      taskType=0
3. 领取浏览  bom_doInteractiveAssignmentForBrowse  actionType=1，带 itemId、jumpUrl、taskType=8
4. 完成浏览  bom_doInteractiveAssignmentForBrowse  actionType=0

签到 assignmentType=5。status=2 或已经完成就跳过。
浏览 assignmentType=1。先领取，打开会场，等倒计时秒数再加 2 秒，再完成。
这次倒计时是 5 秒。交早了是浏览时间不足，重新领取再等一轮。
助力 assignmentType=2 要好友，跳过。
楼层 enc 从当前页面楼层读取，读不到再用这次抓包的值。
这次抓包的京豆名字带「京豆」，按返回的数量计入。
单个任务失败继续下一个。签名和请求都从活动页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, compact, open_venue, task_done, titled
from task_interact import ACTION_DO, ACTION_RECEIVE, BROWSE_EXTRA_SECONDS, InteractClient, find_task

QUERY_API = "https://api.m.jd.com/client.action"
DO_API = "https://api.m.jd.com/api"
PAGE_ID = "4RYbb8NtVAegmT35SuM2N3KKYLWt"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html"
APPID = "i-home_fe"
H5ST_APP = "3c653"
SIGN_FLAG = "11"
DO_CLIENT = "pc"
DO_CLIENT_VERSION = "1.0.0"
STYLE_ID = "00043621"
FLOOR_ID = "134679271"
# 这次抓包楼层上的 enc。页面读不到时用这个。
FLOOR_ENC = (
    "082F6E6EB76A8CBEE15FCF7E92519D4A0C14A052EDB9C9248A0F4121699403D330"
    "C550268BDFDE98887DC58A1568B120034A9EA2DE370845544FEC5ED8F5EA8B"
)
TYPE_SIGN = 5
TYPE_BROWSE = 1
TYPE_ASSIST = 2
SIGN_DONE = 2
BROWSE_TASK_TYPE = 8
SIGN_TASK_TYPE = 0
BROWSE_SECONDS = 5
SUB_DONE = "0"
SUB_RECEIVED = ("1", "2")
SUB_COMPLETED = "103"
WAIT_RE = re.compile(r"(\d+)\s*秒")
FLOOR_JS = r'''(() => {
  const html = document.documentElement ? document.documentElement.innerHTML : "";
  const style = html.match(/"styleId"\s*:\s*"00043621"[\s\S]{0,500}?"enc"\s*:\s*"([0-9A-Fa-f]{80,})"/)
    || html.match(/"enc"\s*:\s*"([0-9A-Fa-f]{80,})"[\s\S]{0,240}?"styleId"\s*:\s*"00043621"/);
  const floor = html.match(/"moduleId"\s*:\s*"?134679271"?[\s\S]{0,240}?"enc"\s*:\s*"([0-9A-Fa-f]{80,})"/)
    || html.match(/"id"\s*:\s*"?134679271"?[\s\S]{0,240}?"enc"\s*:\s*"([0-9A-Fa-f]{80,})"/);
  const enc = (style && style[1]) || (floor && floor[1]) || "";
  const moduleId = (html.match(/"styleId"\s*:\s*"00043621"[\s\S]{0,200}?"moduleId"\s*:\s*"?(\d+)"?/) || [])[1] || "134679271";
  return enc + "," + moduleId;
})()'''


def inner_of(data: Dict[str, Any]) -> Dict[str, Any]:
    payload = data.get("data")
    return payload if isinstance(payload, dict) else {}


def message_of(data: Dict[str, Any]) -> str:
    inner = inner_of(data)
    return str(inner.get("msg") or data.get("resultMsg") or data.get("msg") or data.get("message") or "")


def bean_gain(data: Dict[str, Any]) -> int:
    rewards = inner_of(data).get("successReward") or {}
    if not isinstance(rewards, dict):
        return 0
    total = 0
    for name, quantity in rewards.items():
        if "京豆" in str(name):
            total += as_int(quantity)
    return total


def browse_seconds(task: Dict[str, Any]) -> int:
    matched = WAIT_RE.search(str(task.get("assignmentDesc") or ""))
    seconds = as_int(matched.group(1), BROWSE_SECONDS) if matched else BROWSE_SECONDS
    return seconds if seconds > 0 else BROWSE_SECONDS


def already_done(data: Dict[str, Any]) -> bool:
    sub = str(inner_of(data).get("subCode") or "")
    if sub == SUB_COMPLETED:
        return True
    text = message_of(data)
    return any(mark in text for mark in ("已完成", "已签", "已经签"))


def too_short(data: Dict[str, Any]) -> bool:
    return "浏览时间不足" in message_of(data)


class HardwareClient(InteractClient):
    page = PAGE
    headless = "任务接口会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.bridge()
        self.tasks: List[Dict[str, Any]] = []
        self.floor_id = FLOOR_ID
        self.enc = FLOOR_ENC
        self.load_floor()

    def load_floor(self) -> None:
        raw = str(self.bridge().eval_js(FLOOR_JS) or "")
        enc, _, module_id = raw.partition(",")
        if len(enc) >= 80:
            self.enc = enc
        if module_id.isdigit():
            self.floor_id = module_id

    def query(self) -> Dict[str, Any]:
        def send(_attempt: int):
            stamp = str(int(time.time() * 1000))
            body = compact({"client": self.client, "clientVersion": self.profile.client_version})
            form = {"appid": APPID, "body": body, "sign": SIGN_FLAG, "t": stamp}
            url = QUERY_API + "?" + urlencode({"functionId": "bom_queryInteractiveInfo", "loginType": "2"})
            return page_send(self.bridge(), url, form, self.cookie)

        return request_json("bom_queryInteractiveInfo", send, self.retries, zero_retry=False)

    def do_body(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        body = dict(fields)
        body["client"] = self.client
        body["clientVersion"] = self.profile.client_version
        body["extParam"] = {
            "forceBot": "1",
            "businessData": {},
            "signStr": "-1",
            "sceneid": "babel_" + PAGE_ID,
        }
        body["activity_id"] = PAGE_ID
        body["template_id"] = STYLE_ID
        body["floor_id"] = self.floor_id
        body["enc"] = self.enc
        return body

    def call_do(self, function_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            stamp = str(int(time.time() * 1000))
            inner = compact(self.do_body(fields))
            outer = compact({"appid": APPID, "body": inner, "sign": 11, "t": int(stamp)})
            h5st = self.bridge().sign(
                function_id,
                outer,
                H5ST_APP,
                APPID,
                DO_CLIENT,
                DO_CLIENT_VERSION,
                "",
            )
            form = {
                "functionId": function_id,
                "client": DO_CLIENT,
                "clientVersion": DO_CLIENT_VERSION,
                "appid": APPID,
                "h5st": h5st,
                "body": outer,
                "loginType": "2",
            }
            return page_send(self.bridge(), DO_API, form, self.cookie, method="GET")

        return request_json(function_id, send, self.retries, zero_retry=False)

    def refresh(self) -> None:
        data = self.query()
        inner = inner_of(data)
        if str(inner.get("subCode") or data.get("resultCode") or "") not in ("0", ""):
            raise ApiError(f"获取任务列表失败: {message_of(data) or inner.get('subCode')}", inner.get("subCode"), data)
        if inner.get("login") is False:
            raise ApiError("未登录", payload=data)
        rows = inner.get("assignmentList") or []
        if not isinstance(rows, list):
            raise ApiError("任务列表格式异常", payload=data)
        self.tasks = [row for row in rows if isinstance(row, dict)]

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        return find_task(self.tasks, assignment_id)

    def run(self) -> None:
        try:
            self.refresh()
            if not self.tasks:
                print("五金城：任务列表是空的")
            ids = [str(task.get("encryptAssignmentId") or "") for task in self.tasks]
            for assignment_id in ids:
                task = self.find(assignment_id)
                if not task or not assignment_id:
                    continue
                kind = as_int(task.get("assignmentType"), -1)
                try:
                    if kind == TYPE_SIGN:
                        self.do_sign(task)
                    elif kind == TYPE_BROWSE:
                        self.do_browse(assignment_id)
                    elif kind == TYPE_ASSIST:
                        continue
                except (ApiError, H5stError) as exc:
                    print(f"{task.get('assignmentName') or '任务'} 失败：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def do_sign(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "签到领京豆")
        title = titled("签到", name)
        if task_done(task) or as_int(task.get("status")) == SIGN_DONE:
            return
        data = self.call_do(
            "bom_doInteractiveAssignment",
            {
                "encryptAssignmentId": str(task.get("encryptAssignmentId") or ""),
                "taskType": SIGN_TASK_TYPE,
            },
        )
        if already_done(data):
            print(f"{title}：已完成")
            self.refresh()
            return
        sub = str(inner_of(data).get("subCode") or "")
        if sub != SUB_DONE:
            print(f"{title}：{message_of(data) or sub}")
            return
        self.gain(title, bean_gain(data))
        self.refresh()

    def do_browse(self, assignment_id: str) -> None:
        task = self.find(assignment_id)
        if not task:
            return
        name = str(task.get("assignmentName") or "")
        title = titled("浏览", name)
        if task_done(task):
            print(f"{title}：已完成")
            return
        item_id = str(task.get("itemId") or "")
        jump_url = str(task.get("url") or "")
        if not item_id:
            print(f"{title}：没有可浏览的入口")
            return
        wait = browse_seconds(task)
        for attempt in range(2):
            started = self.call_do(
                "bom_doInteractiveAssignmentForBrowse",
                {
                    "itemId": item_id,
                    "actionType": ACTION_RECEIVE,
                    "encryptAssignmentId": assignment_id,
                    "jumpUrl": jump_url,
                    "taskType": BROWSE_TASK_TYPE,
                },
            )
            if already_done(started):
                print(f"{title}：已完成")
                self.refresh()
                return
            sub = str(inner_of(started).get("subCode") or "")
            if sub == SUB_DONE:
                self.gain(title, bean_gain(started))
                self.refresh()
                return
            if sub not in SUB_RECEIVED:
                print(f"{title}：{message_of(started) or sub}")
                return
            if jump_url:
                open_venue(jump_url, self.user_agent, self.cookie, PAGE, float(wait + BROWSE_EXTRA_SECONDS))
            seconds = wait + BROWSE_EXTRA_SECONDS
            print(f"{title}：等待 {seconds} 秒")
            pause(seconds)
            finished = self.call_do(
                "bom_doInteractiveAssignmentForBrowse",
                {
                    "itemId": item_id,
                    "actionType": ACTION_DO,
                    "encryptAssignmentId": assignment_id,
                    "taskType": BROWSE_TASK_TYPE,
                },
            )
            if too_short(finished) and attempt == 0:
                print(f"{title}：浏览时间不足，重新领取")
                continue
            if already_done(finished):
                print(f"{title}：已完成")
                self.refresh()
                return
            done_sub = str(inner_of(finished).get("subCode") or "")
            if done_sub != SUB_DONE:
                print(f"{title}：{message_of(finished) or done_sub}")
                return
            self.gain(title, bean_gain(finished))
            self.refresh()
            return


def main() -> None:
    run_main(
        lambda cookie: HardwareClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
