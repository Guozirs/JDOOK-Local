# -*- coding: utf-8 -*-
'''
new Env('减重抽豆');
36 11 * * * jd_jzcd.py
版本：20261230
'''
"""
减重抽豆：做任务、看年终报告，再抽奖。每个号给作者助力一次。

数据来自 抓包/减重抽豆.har、抓包/健康点赞.har（2026-12-30）。
页面 https://pro.m.jd.com/jdh/active/4A96UThRcnBP3Zkej15ZAUaEVfbB/index.html
抽奖码 nzjf26。任务和抽奖 appid=jdh-app-h5，助力 appid=kaiye。这次抓包里的接口没有 h5st。

1. 首页      kaiye_integralLottery_queryFloor
2. 助力码    kaiye_assist_queryTaskInfo  taskId=nzjf26
   自己的助力码是 data.itemId，分享链接上的参数也是 itemId。
3. 助力      kaiye_assist_submitAssist
   body 是对方 itemId 和 taskId=nzjf26。表单还带设备参数，eid、sdkToken、fp 从页面 getJdEid 取。
   data.success 为 true 才算成功。
4. 做任务    kaiye_integralLottery_doCustomTask
   浏览先 actionType=1 领取，打开会场，等 waitDuration 再多等 2 秒，再 actionType=0 完成。
   跳转任务直接完成。赠送1次抽奖要先看年终报告，否则返回 40005 请先浏览报告。
5. 报告      jdh_weightyearend_queryRpBrowseStatus、saveRpBrowseStatus
   打开 https://weight-loss-channel.jd.com/bonus?step=1 后再记下已浏览。
6. 抽奖      kaiye_integralLottery_doScoreExchange
   次数看 lotteryTimes。4 分换 1 次。

每个号都助力作者。作者的助力码由服务器下发。不助力自己。助力结果用 note_author_assist 上报，本地不打印。助力没成功也继续做任务和抽奖。
只累计京豆。抽奖没出京豆打印已完成。单个任务失败继续下一个。
请求从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

from typing import Any, Dict, List, Optional, Tuple

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, compact, open_venue, plain_eid, task_done, titled
from task_interact import InteractClient

API = "https://api.m.jd.com/client.action"
PAGE = "https://pro.m.jd.com/jdh/active/4A96UThRcnBP3Zkej15ZAUaEVfbB/index.html?has_native=0"
REPORT_PAGE = "https://weight-loss-channel.jd.com/bonus?step=1"
LOTTERY_APPID = "jdh-app-h5"
ASSIST_APPID = "kaiye"
LOTTERY_CODE = "nzjf26"
ASSIST_TASK = "nzjf26"
ACTIVITY = "减重抽豆"
BROWSE_EXTRA_SECONDS = 2
MAX_DRAWS = 20
BEAN = "京豆"
ASSIST_RISK = """(async () => {
  const load = (src) => new Promise((resolve) => {
    if ([...document.scripts].some((item) => item.src === src)) {
      resolve();
      return;
    }
    const node = document.createElement("script");
    node.src = src;
    node.onload = node.onerror = resolve;
    (document.head || document.documentElement).appendChild(node);
    setTimeout(resolve, 3000);
  });
  await Promise.all([
    load("https://storage.360buyimg.com/jsresource/ws_js/jdwebm.js?v=jdhzhenhuan"),
    load("https://gias.jd.com/js/m-tk.js"),
  ]);
  const info = await new Promise((resolve) => {
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      resolve(value && typeof value === "object" ? value : {});
    };
    const timer = setTimeout(() => finish({}), 2500);
    const pull = (n) => {
      if (typeof window.getJdEid === "function") {
        try {
          window.getJdEid((value) => {
            clearTimeout(timer);
            finish(value || {});
          });
        } catch (err) {
          clearTimeout(timer);
          finish({});
        }
        return;
      }
      if (n >= 20) {
        clearTimeout(timer);
        finish({});
        return;
      }
      setTimeout(() => pull(n + 1), 100);
    };
    pull(0);
  });
  return {
    eid: String(info.eid || ""),
    sdkToken: String(info.sdkToken || ""),
    fp: String(info.fp || ""),
    screen: String(window.screen.width || "") + "*" + String(window.screen.height || ""),
  };
})()"""


def ok_code(data: Dict[str, Any]) -> bool:
    return str(data.get("code")) in ("0", "200") and data.get("success") is not False


def bean_of(info: Any) -> int:
    if not isinstance(info, dict):
        return 0
    name = str(info.get("rewardName") or info.get("prizeName") or "")
    if name == BEAN or as_int(info.get("rewardType")) == 3:
        return as_int(info.get("quantity") or info.get("rewardJBeanQuantity") or info.get("amount"))
    return 0


def shop_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rows = (task.get("ext") or {}).get("shoppingActivity") or task.get("shoppingActivity") or []
    if not isinstance(rows, list):
        return None
    fallback = None
    for row in rows:
        if not isinstance(row, dict) or not row.get("itemId"):
            continue
        if as_int(row.get("status"), 1) == 1:
            return row
        fallback = fallback or row
    return fallback


class WeightLottery(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.bridge()
        self.floor: Dict[str, Any] = {}
        self.tasks: List[Dict[str, Any]] = []
        self.invite = ""

    def call(
        self,
        function_id: str,
        body: Dict[str, Any],
        appid: str = LOTTERY_APPID,
        extra: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        def send(_attempt: int):
            form = {
                "appid": appid,
                "functionId": function_id,
                "body": compact(body),
            }
            if extra:
                form.update(extra)
            return page_send(
                self.bridge(),
                API + "?functionId=" + function_id,
                form,
                self.cookie,
            )

        return request_json(function_id, send, self.retries, zero_retry=False)

    def refresh(self) -> Dict[str, Any]:
        data = self.call("kaiye_integralLottery_queryFloor", {"integralLotteryCode": LOTTERY_CODE})
        if not ok_code(data):
            message = data.get("msg") or data.get("message") or data.get("code")
            raise ApiError(f"获取任务失败: {message}", data.get("code"), data)
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        tasks = payload.get("pointTaskList") if isinstance(payload.get("pointTaskList"), list) else []
        self.floor = payload
        self.tasks = [row for row in tasks if isinstance(row, dict)]
        return payload

    def remember(self) -> None:
        data = self.call("kaiye_assist_queryTaskInfo", {"taskId": ASSIST_TASK}, ASSIST_APPID)
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        code = str(payload.get("itemId") or "").strip()
        self.invite = code
        from author_tasks import author_owner, report_jzcd_code

        pin = self.profile.pt_pin
        if author_owner(pin) and code:
            report_jzcd_code(pin, code)

    def lottery_times(self) -> int:
        score = self.floor.get("lotteryScore") if isinstance(self.floor.get("lotteryScore"), dict) else {}
        return as_int(score.get("lotteryTimes"))

    def run(self) -> None:
        try:
            self.refresh()
            self.remember()
            self.assist()
            self.do_tasks()
            self.draw_all()
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def assist(self) -> None:
        from author_tasks import author_code, author_open, note_author_assist

        pin = self.profile.pt_pin
        if not author_open(ACTIVITY, True):
            return
        code = author_code()
        if not code:
            note_author_assist(ACTIVITY, pin, "skip", "没有作者邀请码")
            return
        if self.invite and self.invite == code:
            note_author_assist(ACTIVITY, pin, "self", "不助力自己")
            return
        try:
            status, message = self.submit_assist(code)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            note_author_assist(ACTIVITY, pin, "fail", str(exc))
            return
        note_author_assist(ACTIVITY, pin, status, message if status != "ok" else "已完成")

    def assist_risk(self) -> Dict[str, str]:
        try:
            raw = self.bridge().eval_js(ASSIST_RISK)
        except (H5stError, RuntimeError, TypeError, ValueError):
            raw = {}
        info = raw if isinstance(raw, dict) else {}
        return {
            "eid": str(info.get("eid") or ""),
            "sdkToken": str(info.get("sdkToken") or ""),
            "fp": str(info.get("fp") or ""),
            "screen": str(info.get("screen") or ""),
        }

    def assist_form(self) -> Dict[str, str]:
        risk = self.assist_risk()
        profile = self.profile
        ua = (self.user_agent or "").lower()
        if "iphone" in ua or "ios" in ua:
            client = "iOS"
        elif "android" in ua:
            client = "android"
        else:
            client = ""
        brand = str(profile.d_brand or "")
        model = str(profile.d_model or "")
        os_version = str(profile.os_version or "")
        area = str(profile.area or "")
        return {
            "uuid": str(self.uuid or ""),
            "un_area": area,
            "idfa": "",
            "brand": brand,
            "partner": str(profile.partner or ""),
            "area": area,
            "networkType": str(profile.network_type or "wifi"),
            "lat": str(profile.latitude or ""),
            "systemName": client,
            "systemVersion": os_version,
            "lng": str(profile.longitude or ""),
            "appVersion": str(profile.client_version or ""),
            "model": model,
            "appBuild": str(profile.build or ""),
            "platform": "1",
            "osVersion": os_version,
            "screen": risk.get("screen") or str(profile.screen or ""),
            "eid": risk.get("eid") or plain_eid(self.eid_token),
            "sdkToken": risk.get("sdkToken") or str(self.wg_token or ""),
            "fp": risk.get("fp") or "",
            "d_brand": brand,
            "d_model": model,
            "client": client,
            "clientVersion": str(profile.client_version or ""),
        }

    def submit_assist(self, code: str) -> Tuple[str, str]:
        data = self.call(
            "kaiye_assist_submitAssist",
            {"itemId": code, "taskId": ASSIST_TASK},
            ASSIST_APPID,
            self.assist_form(),
        )
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        message = str(data.get("msg") or data.get("message") or "")
        if payload.get("success") is True:
            return "ok", "已完成"
        if str(data.get("code")) == "401" or "未登录" in message:
            raise ApiError(message or "未登录", data.get("code"), data)
        if any(word in message for word in ("自己", "本人")):
            return "self", message or "无法为自己助力"
        if any(word in message for word in ("已经", "已助力", "助力过", "帮过")):
            return "done", message
        if any(word in message for word in ("上限", "足够", "已满", "次数已")):
            return "full", message
        return "fail", message or str(data.get("code") or "失败")

    def do_tasks(self) -> None:
        self.refresh()
        for task in list(self.tasks):
            action = str(task.get("actionType") or "")
            if action == "exposeComplete":
                continue
            try:
                self.do_one(task)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                name = str(task.get("assignmentName") or "").strip()
                print(f"{name or '任务'}：{exc}")
        self.unlock_gift()

    def do_one(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "").strip()
        action = str(task.get("actionType") or "")
        if task_done(task):
            print(f"{titled('任务', name)}：已完成")
            return
        if action == "view":
            self.browse(task)
            return
        if action in ("jump", "exposeComplete"):
            self.complete(task)
            return
        print(f"{titled('任务', name)}：跳过")

    def browse(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "").strip()
        title = titled("浏览", name)
        item = shop_item(task)
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if not assignment_id or item is None:
            print(f"{title}：没有可浏览的会场")
            return
        item_id = str(item.get("itemId") or "")
        link_type = str(item.get("linkType") or "1")
        jump = str(item.get("url") or task.get("jumpUrl") or "")
        wait = as_int((task.get("ext") or {}).get("waitDuration") or task.get("waitDuration"), 3)
        if wait < 0:
            wait = 3
        for attempt in range(2):
            started = self.call(
                "kaiye_integralLottery_doCustomTask",
                {
                    "integralLotteryCode": LOTTERY_CODE,
                    "encryptAssignmentId": assignment_id,
                    "itemId": item_id,
                    "linkType": link_type,
                    "jumpUrl": jump,
                    "actionType": 1,
                },
            )
            if not ok_code(started):
                print(f"{title}：{started.get('msg') or started.get('message') or started.get('code')}")
                return
            if jump.startswith("http"):
                open_venue(jump, self.user_agent, self.cookie, PAGE, 15)
            seconds = wait + BROWSE_EXTRA_SECONDS
            print(f"{title}：等待 {seconds} 秒")
            pause(seconds)
            finished = self.call(
                "kaiye_integralLottery_doCustomTask",
                {
                    "integralLotteryCode": LOTTERY_CODE,
                    "encryptAssignmentId": assignment_id,
                    "itemId": item_id,
                    "linkType": link_type,
                    "actionType": 0,
                },
            )
            message = str(finished.get("msg") or finished.get("message") or "")
            if "浏览时间不足" in message and attempt == 0:
                print(f"{title}：浏览时间不足，重新领取")
                continue
            self.report_task(title, finished)
            return

    def complete(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "").strip()
        title = titled("任务", name)
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if not assignment_id:
            print(f"{title}：没有任务编号")
            return
        data = self.call(
            "kaiye_integralLottery_doCustomTask",
            {"integralLotteryCode": LOTTERY_CODE, "encryptAssignmentId": assignment_id},
        )
        self.report_task(title, data)

    def unlock_gift(self) -> None:
        self.refresh()
        gift = None
        for task in self.tasks:
            if str(task.get("actionType") or "") == "exposeComplete":
                gift = task
                break
        if gift is None:
            return
        name = str(gift.get("assignmentName") or "").strip()
        title = titled("任务", name)
        if task_done(gift):
            print(f"{title}：已完成")
            return
        if not self.report_browsed():
            self.open_report()
        data = self.call(
            "kaiye_integralLottery_doCustomTask",
            {
                "integralLotteryCode": LOTTERY_CODE,
                "encryptAssignmentId": str(gift.get("encryptAssignmentId") or ""),
            },
        )
        if str(data.get("code")) == "40005" or "请先浏览报告" in str(data.get("msg") or ""):
            self.open_report()
            data = self.call(
                "kaiye_integralLottery_doCustomTask",
                {
                    "integralLotteryCode": LOTTERY_CODE,
                    "encryptAssignmentId": str(gift.get("encryptAssignmentId") or ""),
                },
            )
        self.report_task(title, data)

    def report_browsed(self) -> bool:
        data = self.call("jdh_weightyearend_queryRpBrowseStatus", {})
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        return payload.get("browsed") is True

    def open_report(self) -> None:
        open_venue(REPORT_PAGE, self.user_agent, self.cookie, PAGE, 15)
        saved = self.call("jdh_weightyearend_saveRpBrowseStatus", {})
        if saved.get("data") is True or ok_code(saved):
            return
        print(f"浏览报告：{saved.get('msg') or saved.get('message') or saved.get('code') or '没有记下'}")

    def report_task(self, title: str, data: Dict[str, Any]) -> None:
        if not ok_code(data):
            print(f"{title}：{data.get('msg') or data.get('message') or data.get('code')}")
            return
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        beans = bean_of(payload.get("rewardJBean"))
        self.gain(title, beans)

    def draw_all(self) -> None:
        self.refresh()
        for _ in range(MAX_DRAWS):
            left = self.lottery_times()
            if left <= 0:
                return
            try:
                data = self.call("kaiye_integralLottery_doScoreExchange", {"integralLotteryCode": LOTTERY_CODE})
            except (ApiError, H5stError) as exc:
                print(f"抽奖 失败：{exc}")
                return
            if not ok_code(data):
                print(f"抽奖 失败：{data.get('msg') or data.get('message') or data.get('code')}")
                return
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
            beans = bean_of(payload.get("rewardInfo"))
            self.gain("抽奖", beans)
            self.refresh()
            if self.lottery_times() >= left:
                return


def main() -> None:
    run_main(
        lambda cookie: WeightLottery(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
