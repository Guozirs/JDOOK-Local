# -*- coding: utf-8 -*-
'''
new Env('小说赚钱');
0 20 * * * jd_xszq.py
版本：20261224
'''
"""
小说赚钱：签到、打卡、访问和桌面组件，再翻几页领金币，结束后提到京东钱包。每个号运行五分钟以内。

数据来自 抓包/ios小说赚钱和刷视频.har。
页面 https://pro.m.jd.com/mall/active/vUg6WrxmsxxG9aAedJnQKNcoMvn/index.html
活动接口按苹果抓包走 POST https://api.m.jd.com/<functionId>，Cookie 是 pt_key。iOS 抓的号先跑，安卓号跟在后面。
表单 client=wh5，appid=video-redbag-h5，多数请求带 h5st。阅读页 toc-reader.m.jd.com 仍用 pt_key。

1. 任务列表  videoRedPacketHomePage_info
2. 签到      videoHb_sign_cash
   body 是 {}。busiCode 2001 是今天已签。
3. 领取浏览  videoRedPacketHomePage_accept
4. 完成任务  videoRedPacketHomePage_done
   浏览 type 20、40。status 0 先领取，等 waitDuration 再加 2 秒后完成。
   type 40 完成时带 browseDoneTaskFromReader。抓包里阅读任务 waitDuration 是 120 秒。
   领取后打开任务里的阅读页，等待期间同时翻页领金币。
5. 打卡      type 32，直接完成。
6. 金刚位    type 43。status 0 先打开 url，status 1 再完成领奖。
7. 桌面组件  type 34。先 accept，再打开抓包里的组件入口，然后用 redBagWidget=1 回到活动页完成。
   完成时 subPlayType 是 395，带 preTaskStep、extMap.scType 和 scTp。
8. 看小说赚金币  type 39。说明是再看1页领金币，进度看 cnt / needCnt。
   翻页接口  videoHb_newCustomerHbLayer
             videoHb_doFlipDownTask
   抓包 layer body 是 accessScene=novel。翻页 body 是 flipDownType=1、accessScene=novel、autoPageDown=1。
   阅读翻页用剩下的时间，给提现留出余量。到点就停。
9. 风控    zeldaLink
   页面 zeldaOpenFlag 为 isOpen 时，签到、打卡、浏览和翻页前先发。失败只记下，后面的任务照做。
10. 兑换现金  videoRedPacketHomePage_queryMoney
             videoRedPacketHomePage_exchangeCash
11. 提现     页面 https://pro.m.jd.com/mall/active/3dc7hLktMo5bYGPQFgF3NHPT9ih4/index.html
             videoHbCw_homePage
             videoHbCw_waitDoCwCards
             videoHbCw_doCw
   现金档在 cwCardFloor.cards。cwStatus 0 且没有 buttonTip 才能提。点开后 waitCards 里再选金额最高的一档，提到京东钱包。

浏览、阅读等待、分享、关注、裂变和打开阅读 App 不做。单个任务失败继续下一个。
每个号从开跑起五分钟到点就停，先提现再结束。跑久了必黑。
金币只打印。奖励名称正好是京豆才计入。
页面仍用浏览器打开。签名和活动请求都从页面里发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import json
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    note_run,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send, request_json
from proxy_pool import ProxyError, pool
from task_common import as_int, compact, open_venue, titled

PAGE_ID = "vUg6WrxmsxxG9aAedJnQKNcoMvn"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?isDiscoveryStandalonePage=0"
)
CASH_PAGE_ID = "3dc7hLktMo5bYGPQFgF3NHPT9ih4"
CASH_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + CASH_PAGE_ID
    + "/index.html?useractivity=1&has_native=0&usertype=1&floatType=2"
)
API = "https://api.m.jd.com/"
APPID = "video-redbag-h5"
CLIENT = "wh5"
H5ST_APP = {
    "videoRedPacketHomePage_info": "d51cc",
    "videoRedPacketHomePage_accept": "57a9c",
    "videoRedPacketHomePage_done": "12bf2",
    "videoRedPacketHomePage_queryMoney": "a3b98",
    "videoRedPacketHomePage_exchangeCash": "8c80c",
    "videoHb_sign_cash": "6aa44",
    "videoHb_newCustomerHbLayer": "395e9",
    "videoHb_doFlipDownTask": "e23c8",
    "zeldaLink": "caa07",
    "videoHbCw_homePage": "7f9c4",
    "videoHbCw_waitDoCwCards": "51ff9",
    "videoHbCw_doCw": "c5b74",
    "videoHbCw_myHbSummary": "db1c6",
}
READER_FUNCS = {"videoHb_newCustomerHbLayer", "videoHb_doFlipDownTask"}
CASH_FUNCS = {
    "videoHbCw_homePage",
    "videoHbCw_waitDoCwCards",
    "videoHbCw_doCw",
    "videoHbCw_myHbSummary",
}
WIDGET_HOME = (
    "https://jdread-api.jd.com/h5/book_fiction/home?channel=discovery"
    "&disable_drag_refresh=1&discoverySource=fenxianghuiliu&f=1&fromWidget=1"
    "&novelSource=jd_mfxs_discovery_395&scTp=8&source=jd_mfxs_discovery_main&ttttt=3"
)
WIDGET_PLAY = "395"
WIDGET_SC_TP = "8"
WIDGET_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?has_native=0&useractivity=0&isDiscoveryStandalonePage=0"
    + "&activitySource=1&usertype=0&handTipSwitch=true&subPlayType=-100"
    + "&accessScene=novel&redBagWidget=1&scTp=8&redBagSource=jd_mfxs_discovery_395"
    + "&novelPlayType=395"
)
ACCESS = "novel"
READER_HOME = (
    "https://toc-reader.m.jd.com/reader/?app=jd-mp&client=web&os={os}"
    "&ov=jd_map_jd_mfxs_discovery_345&noHome=1&source=jd_mfxs_discovery_345"
    "&playtype=345&hideNavi=1"
)
CASH_CARD_TYPES = {0, 1, 3, 10}
_ZELDA_JS = r"""
const crypto = require("crypto");
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789^@$#~!*-";
let key = "";
const rnd = crypto.randomBytes(16);
for (let i = 0; i < 16; i++) key += chars[rnd[i] % 70];
function aes(text) {
  const buf = Buffer.from(key, "utf8");
  const cipher = crypto.createCipheriv("aes-128-cbc", buf, buf);
  return Buffer.concat([cipher.update(Buffer.from(String(text), "utf8")), cipher.final()]).toString("base64");
}
const raw = String(input.rpk || "").replace(/\s+/g, "");
const pem = raw.indexOf("BEGIN") >= 0 ? input.rpk : ("-----BEGIN PUBLIC KEY-----\n" + raw.replace(/(.{64})/g, "$1\n") + "\n-----END PUBLIC KEY-----");
const rsa = crypto.publicEncrypt({
  key: pem,
  padding: crypto.constants.RSA_PKCS1_OAEP_PADDING,
  oaepHash: "sha256",
}, Buffer.from(key, "utf8")).toString("base64");
process.stdout.write(JSON.stringify({
  charmander: encodeURIComponent(aes(input.payload)),
  squirtle: encodeURIComponent(aes(String(input.stamp))),
  bulbasaur: encodeURIComponent(rsa),
}));
"""
BROWSE_EXTRA = 2
FLIP_LIMIT = 80
FLIP_WAIT_DEFAULT = 6
RUN_LIMIT = 5 * 60
WITHDRAW_RESERVE = 45
TYPE_SCAN = 20
TYPE_SIGN = 21
TYPE_SHARE = 23
TYPE_FOLLOW = 24
TYPE_SECONDS = 25
TYPE_JUMP = 28
TYPE_FISSION = 29
TYPE_RESERVE = 31
TYPE_CHECK = 32
TYPE_WIDGET = 34
TYPE_READ_PAGE = 39
TYPE_BROWSE = 40
TYPE_KINGKONG = 43
TYPE_DRAMA = 44
TYPE_READ_APP = 45
SKIP_TYPES = {
    TYPE_SCAN: "浏览",
    TYPE_SECONDS: "浏览",
    TYPE_BROWSE: "阅读",
    TYPE_SHARE: "分享",
    TYPE_FOLLOW: "关注",
    TYPE_JUMP: "跳转",
    TYPE_FISSION: "裂变",
    TYPE_RESERVE: "预约",
    TYPE_DRAMA: "短剧",
    TYPE_READ_APP: "打开阅读",
}
FALLBACK_BOARD = {
    "signInTaskCode": "3iEo3dbSZGejXKwjQgLzuEc4sYak",
    "checkTaskCode": "4J2Kw96dhNirRsFDbHQfjU4kWhEM",
    "shortCutTaskCode": "3x72qEgG2CVtDRPSF416XmMQFnLG",
    "kingKongVisitTaskCode": "jmf6vzDWwFsP2euC8LJEQdW8SqY",
    "readAppTaskCode": "2SPscnrwJUX5oaPrLEUqqeUpaWCe",
    "browseLeadTaskCode": "4VCp9RtaQCX6bLLATNLYDwU4tyQS",
    "browseLeadTaskCode_2": "d71j3Z8FCvYDAoV1o2BGeTJ9rXE",
    "browseLeadTaskCode_3": "25QDjLVkDCuN2JWxJw5ffF8ddGkT",
    "browseLeadTaskCode_4": "3xsCW73QS8xBuxhix9vrjeZ7vgda",
    "browseLeadTaskCode_5": "PnpfqWJintxb5UjrAVbino8BFmR",
    "browseLeadTaskCode_6": "gTnASYeSHMZQMpe7WAZx1hwqY66",
    "browseLeadTaskCode_7": "414dqMgHzC3oHvGKLA4mXNVeKnX1",
    "browseLeadTaskCode_8": "2VCrgSmhDK8gCiRRakdhmCLfXEps",
    "browseLeadTaskCode_9": "2BcQxtea6J15MRoKGDs3FBAp6TdF",
    "browseType": "2",
    "browseType_2": "2",
    "browseType_3": "2",
    "browseType_4": "2",
    "browseType_5": "2",
    "browseType_6": "2",
    "browseType_7": "2",
    "browseType_8": "2",
    "browseType_9": "2",
    "browseDoneTaskFromReader": "1",
    "browseDoneTaskFromReader_2": "1",
    "browseDoneTaskFromReader_3": "1",
    "browseDoneTaskFromReader_4": "1",
    "browseDoneTaskFromReader_5": "1",
    "browseDoneTaskFromReader_6": "1",
    "browseDoneTaskFromReader_7": "1",
    "browseDoneTaskFromReader_8": "1",
    "browseDoneTaskFromReader_9": "1",
    "zeldaOpenFlag": "isOpen",
}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("assignmentName") or task.get("title") or task.get("assignmentId") or "任务")


def task_type(task: Dict[str, Any]) -> int:
    return as_int(task.get("type"))


def task_status(task: Dict[str, Any]) -> str:
    return str(task.get("status") or "")


def wait_seconds(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("waitDuration")), 0)


def reward_coins(data: Dict[str, Any]) -> int:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    return max(
        as_int(
            payload.get("rewardValue")
            or payload.get("goldCoin")
            or data.get("rewardValue")
            or data.get("goldCoin")
        ),
        0,
    )


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def payload_of(data: Dict[str, Any]) -> Dict[str, Any]:
    payload = data.get("data")
    return payload if isinstance(payload, dict) else {}


def card_amount(card: Dict[str, Any]) -> float:
    return as_float(card.get("amountStr") or card.get("amount") or card.get("hbAmountStr"))


def cash_card_ok(card: Dict[str, Any], now_ms: int) -> bool:
    if as_int(card.get("cardType"), -1) not in CASH_CARD_TYPES:
        return False
    if as_int(card.get("cwStatus"), -1) != 0:
        return False
    if card.get("buttonTip"):
        return False
    if as_int(card.get("cardType")) == 10:
        expire = as_int(card.get("expireDate"))
        if expire and expire <= now_ms:
            return False
    return card_amount(card) > 0


def ok_busi(data: Dict[str, Any]) -> bool:
    return str(data.get("code")) == "0" and str(data.get("busiCode") or "0") in ("0", "")


def fail_text(data: Dict[str, Any]) -> str:
    return str(data.get("message") or data.get("msg") or data.get("busiCode") or data.get("code") or "失败")


def real_client(user_agent: str) -> str:
    text = (user_agent or "").lower()
    if "android" in text:
        return "android"
    if "harmony" in text:
        return "harmony"
    return "ios"


def novel_play_type(page: str) -> str:
    query = parse_qs(urlparse(page).query)
    values = query.get("novelPlayType") or query.get("subPlayType") or []
    return str(values[0]) if values and values[0] else "345"


def url_sub_play_type(page: str) -> str:
    query = parse_qs(urlparse(page).query)
    values = query.get("subPlayType") or []
    return str(values[0]) if values and values[0] else "-100"


def zelda_body(rpk: str, payload: str, stamp: str) -> Dict[str, str]:
    from aesbox import zelda
    try:
        data = zelda(rpk, payload, stamp)
    except Exception as exc:
        raise ApiError(f"zelda 加密失败: {exc}") from exc
    return {
        "charmander": str(data.get("charmander") or ""),
        "squirtle": str(data.get("squirtle") or ""),
        "bulbasaur": str(data.get("bulbasaur") or ""),
    }


def parse_board(html: str) -> Dict[str, Any]:
    marker = '"boardParams"'
    start = html.find(marker)
    if start < 0:
        return {}
    brace = html.find("{", start)
    if brace < 0:
        return {}
    try:
        data, _ = json.JSONDecoder().raw_decode(html[brace:])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def code_index(name: str, prefix: str) -> str:
    if name == prefix:
        return "0"
    if name.startswith(prefix + "_"):
        return name.split("_", 1)[1] or "0"
    return "0"


def list_params(
    board: Dict[str, Any], client: str, play: str, sub_play: str, sc_tp: str = ""
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    browse_type = {"0": str(board.get("browseType") or "2")}
    browse_from = {"0": "1" if str(board.get("browseDoneTaskFromReader") or "") == "1" else "0"}
    for key, value in board.items():
        if key.startswith("browseType"):
            browse_type[code_index(key, "browseType")] = str(value or "2")
        if key.startswith("browseDoneTaskFromReader"):
            browse_from[code_index(key, "browseDoneTaskFromReader")] = "1" if str(value) == "1" else "0"
    mapping = (
        ("scanTaskCode", "20", {}),
        ("signInTaskCode", "21", {"signTaskSource": "2", "subPlayType": sub_play, "scTp": ""}),
        ("videoFollowTaskCode", "24", {}),
        ("liveFollowTaskCode", "24", {}),
        ("shareTaskCode", "23", {}),
        ("secondsTaskCode", "25", {"subPlayType": sub_play}),
        ("jumpTaskCode", "28", {}),
        ("fissionTaskCode", "29", {}),
        ("reserveTaskCode", "31", {}),
        ("checkTaskCode", "32", {"subPlayType": sub_play, "scTp": ""}),
        ("shortCutTaskCode", "34", {"preTaskStep": "1", "subPlayType": sub_play, "scTp": sc_tp}),
        ("ylbTaskCode", "35", {}),
        ("browseLeadTaskCode", "40", {"subPlayType": sub_play}),
        ("kingKongVisitTaskCode", "43", {"subPlayType": play}),
        ("dramaEpisodeTaskCode", "44", {}),
        ("readAppTaskCode", "45", {}),
    )
    for key, value in board.items():
        assignment = str(value or "").strip()
        if not assignment:
            continue
        for prefix, kind, extra in mapping:
            if key != prefix and not key.startswith(prefix + "_"):
                continue
            row = {
                "type": kind,
                "assignmentId": assignment,
                "activitySource": "1",
                "realClient": client,
                "floatType": "1",
            }
            row.update(extra)
            if kind == "40":
                index = code_index(key, prefix)
                row["browseLeadTaskCodeIndex"] = index
                row["browseType"] = browse_type.get(index) or browse_type.get("0") or "2"
                row["browseDoneTaskFromReader"] = browse_from.get(index) or browse_from.get("0") or "1"
            rows.append(row)
            break
    return rows


class NovelClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.coins = 0
        self.client_name = real_client(self.user_agent)
        self.play = novel_play_type(PAGE)
        self.sub_play = url_sub_play_type(PAGE)
        self.from_widget = ""
        self.sc_tp = ""
        self.board: Dict[str, Any] = dict(FALLBACK_BOARD)
        self.rpk = ""
        self._cash_eid = ""
        self._deadline = 0.0
        self._bridge: Optional[EdgeBridge] = EdgeBridge(self.user_agent, PAGE, headless=None)

    def remain(self) -> float:
        if not self._deadline:
            return float(RUN_LIMIT)
        return self._deadline - time.time()

    def time_up(self, reserve: int = 0) -> bool:
        return self.remain() <= reserve

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def client_version(self) -> str:
        return self.profile.client_version or "16.2.50"

    def cash_eid(self) -> str:
        if not self._cash_eid:
            self._cash_eid = self._bridge.eid()
        return self._cash_eid

    def call(self, function_id: str, body: Dict[str, Any], reader: bool = False) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self._bridge
            stamp = str(int(time.time() * 1000))
            body_text = compact(body)
            version = self.client_version()
            form = {
                "functionId": function_id,
                "appid": APPID,
                "body": body_text,
                "client": CLIENT,
                "clientVersion": version,
                "t": stamp,
            }
            reader_call = reader or function_id in READER_FUNCS
            cash_call = function_id in CASH_FUNCS
            zelda_plain = function_id == "zeldaLink" and reader
            if function_id == "videoRedPacketHomePage_info":
                form["area"] = self.profile.area or ""
                form["d_brand"] = self.profile.d_brand or ""
                form["d_model"] = self.profile.d_model or ""
                form["networkType"] = self.profile.network_type or "wifi"
            if cash_call:
                form["eid"] = self.cash_eid()
                form["osVersion"] = self.profile.os_version or ""
            if reader_call or zelda_plain:
                form["loginType"] = "2"
            app = H5ST_APP.get(function_id, "")
            if app and not zelda_plain:
                form["h5st"] = bridge.sign(
                    function_id, body_text, app, APPID, CLIENT, version, stamp
                )
            if not zelda_plain:
                form["x-api-eid-token"] = self.eid_token
            if (
                not reader_call
                and not cash_call
                and not zelda_plain
                and self.wg_token
            ):
                form["xReqSdkToken"] = self.wg_token
            return page_send(bridge, API + function_id, form, self.cookie)

        return request_json(function_id, send, self.retries, http_prefix=f"{function_id} ")

    def load_board(self) -> None:
        try:
            html = str(self._bridge.eval_js("document.documentElement.outerHTML") or "")
        except (ApiError, H5stError):
            html = ""
        board = parse_board(html)
        if board:
            self.board = board
            print("已读取页面任务配置")
            return
        print("页面任务配置没有读到，使用抓包里的任务编号")

    def info_body(self) -> Dict[str, Any]:
        return {
            "subPlayType": self.play or "345",
            "activitySource": "1",
            "playtype": "-100",
            "realClient": self.client_name,
            "floatType": "1",
            "extParam": {},
            "querySource": "panel_info",
            "accessScene": ACCESS,
            "infoStyle": "1",
            "fromWidget": self.from_widget,
            "isDiscoveryStandalonePage": "0",
            "contentPosition": "",
            "listParams": list_params(
                self.board, self.client_name, self.play, self.sub_play, self.sc_tp
            ),
        }

    def tasks(self) -> List[Dict[str, Any]]:
        data = self.call("videoRedPacketHomePage_info", self.info_body())
        if str(data.get("busiCode")) == "3":
            raise ApiError("尚未登录，登录后再查任务", data.get("busiCode"), data)
        if str(data.get("code")) != "0" or str(data.get("busiCode") or "0") not in ("0", ""):
            raise ApiError(f"查询任务失败: {fail_text(data)}", data.get("code"), data)
        rows = data.get("data")
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if isinstance(row, dict):
                out.append(row)
        if out and out[0].get("rpk"):
            self.rpk = str(out[0].get("rpk") or "")
        return out

    def zelda_open(self) -> bool:
        return str(self.board.get("zeldaOpenFlag") or "") == "isOpen"

    def zelda(self, payload: str, stamp: str = "", reader: bool = False) -> None:
        if not self.zelda_open() or not self.rpk:
            return
        try:
            body = zelda_body(self.rpk, payload, stamp or str(int(time.time() * 1000)))
            self.call("zeldaLink", body, reader=reader)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"zelda：{exc}")

    def note(self, title: str, data: Dict[str, Any]) -> None:
        coins = reward_coins(data)
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        name = str(payload.get("rewardName") or "")
        if name == "京豆" and coins:
            self.beans += coins
            print(f"{title}：京豆🥔 x{coins}")
            return
        if coins:
            self.coins += coins
            print(f"{title}：金币 x{coins}")
            return
        print(f"{title}：已完成")

    def sign(self, rows: List[Dict[str, Any]]) -> None:
        sign_task = next((row for row in rows if task_type(row) == TYPE_SIGN), None)
        if sign_task and task_status(sign_task) == "2":
            print("签到：今天已签到")
            return
        self.zelda("novelSignTask")
        data = self.call("videoHb_sign_cash", {})
        if str(data.get("busiCode")) == "2001":
            print("签到：今天已签到")
            return
        if not ok_busi(data):
            print(f"签到：{fail_text(data)}")
            return
        self.note("签到", data)

    def accept(self, task: Dict[str, Any]) -> Dict[str, Any]:
        body = {
            "type": str(task_type(task)),
            "taskRewardType": task.get("rewardType") or 1,
            "assignmentId": task.get("assignmentId"),
            "itemId": task.get("itemId"),
            "activitySource": "1",
            "realClient": self.client_name,
            "floatType": "1",
            "preTaskStep": "",
            "compDataBurying": "",
            "isUmc": "",
            "popupActionType": "",
            "browseType": task.get("browseType") or "",
            "accessScene": ACCESS,
        }
        return self.call("videoRedPacketHomePage_accept", body)

    def accept_widget(self, task: Dict[str, Any]) -> Dict[str, Any]:
        body = {
            "type": "34",
            "taskRewardType": task.get("rewardType") or 1,
            "assignmentId": task.get("assignmentId"),
            "activitySource": "1",
            "realClient": self.client_name,
            "floatType": "1",
            "preTaskStep": task.get("preTaskStep") or "1",
            "compDataBurying": "",
            "isUmc": "",
            "accessScene": ACCESS,
        }
        return self.call("videoRedPacketHomePage_accept", body)

    def done(self, task: Dict[str, Any], scene: str = "1", reader: bool = False) -> Dict[str, Any]:
        kind = str(task_type(task))
        if kind == "40":
            body = {
                "type": kind,
                "assignmentId": task.get("assignmentId"),
                "itemId": task.get("itemId"),
                "taskRewardType": task.get("rewardType") or 1,
                "activitySource": "1",
                "accessScene": ACCESS,
                "browseType": task.get("browseType") or "2",
                "isAdJump": task.get("isAdJump") or "0",
                "browseDoneTaskFromReader": str(task.get("browseDoneTaskFromReader") or "1"),
            }
            return self.call("videoRedPacketHomePage_done", body, reader=True)
        body = {
            "type": kind,
            "assignmentId": task.get("assignmentId"),
            "taskRewardType": task.get("rewardType") or 1,
            "browseDoneTaskScene": scene,
            "activitySource": "1",
            "realClient": self.client_name,
            "sp": "",
            "accessScene": ACCESS,
            "browseType": task.get("browseType") or "",
            "isAdJump": task.get("isAdJump") or "",
            "scTp": "",
        }
        if task.get("itemId") not in (None, ""):
            body["itemId"] = task.get("itemId")
        if task.get("subPlayType"):
            body["subPlayType"] = task.get("subPlayType")
        return self.call("videoRedPacketHomePage_done", body, reader=reader)

    def done_widget(self, task: Dict[str, Any]) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "type": "34",
            "assignmentId": task.get("assignmentId"),
            "taskRewardType": task.get("rewardType") or 1,
            "browseDoneTaskScene": "",
            "activitySource": "1",
            "realClient": self.client_name,
            "sp": "",
            "accessScene": ACCESS,
            "browseType": "",
            "isAdJump": "",
            "subPlayType": WIDGET_PLAY,
            "preTaskStep": task.get("preTaskStep") or "1",
            "extMap": {"scType": self.sc_tp or WIDGET_SC_TP},
            "scTp": self.sc_tp or WIDGET_SC_TP,
        }
        if task.get("itemId") not in (None, ""):
            body["itemId"] = task.get("itemId")
        return self.call("videoRedPacketHomePage_done", body)

    def open_activity(self, page: str) -> None:
        self._bridge.goto(page, PAGE_ID)
        self.play = novel_play_type(page)
        self.sub_play = url_sub_play_type(page)
        query = parse_qs(urlparse(page).query)
        widget = query.get("redBagWidget") or query.get("redbagWidget") or []
        sc_tp = query.get("scTp") or []
        self.from_widget = str(widget[0]) if widget and widget[0] else ""
        self.sc_tp = str(sc_tp[0]) if sc_tp and sc_tp[0] else ""

    def finish_widget(self, task: Dict[str, Any]) -> None:
        title = titled("桌面组件", task_name(task))
        if task_status(task) == "2":
            print(f"{title}：已完成")
            return
        if task_status(task) == "0":
            accepted = self.accept_widget(task)
            if not ok_busi(accepted):
                print(f"{title}：{fail_text(accepted)}")
        open_venue(WIDGET_HOME, self.user_agent, self.cookie, PAGE, 15)
        pause(2, title)
        try:
            self.open_activity(WIDGET_PAGE)
            rows = self.tasks()
            fresh = next(
                (
                    row
                    for row in rows
                    if str(row.get("assignmentId")) == str(task.get("assignmentId"))
                ),
                task,
            )
            if task_status(fresh) == "2":
                print(f"{title}：已完成")
                return
            data = self.done_widget(fresh)
            if not ok_busi(data):
                print(f"{title}：{fail_text(data)}")
                return
            self.note(title, data)
        finally:
            self.open_activity(PAGE)

    def reader_url(self, task: Optional[Dict[str, Any]] = None) -> str:
        if task:
            url = str(task.get("url") or task.get("jump") or task.get("jumpLink") or "")
            if url.startswith("http"):
                return url
        os_name = "android" if self.client_name == "android" else "ios"
        return READER_HOME.format(os=os_name)

    def open_reader(self, task: Optional[Dict[str, Any]] = None) -> None:
        open_venue(
            self.reader_url(task),
            self.user_agent,
            self.cookie,
            PAGE,
            15,
        )

    def load_flip(self) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        payload = self.layer()
        info = payload.get("flipDownInfo") if isinstance(payload.get("flipDownInfo"), dict) else {}
        config = payload.get("layerConfigInfo") if isinstance(payload.get("layerConfigInfo"), dict) else {}
        return info, config

    def do_flip(self, info: Dict[str, Any], started: int = 0) -> Dict[str, Any]:
        started = started or int(time.time() * 1000)
        self.zelda("novelFlipDownTask", f"{started},{int(time.time() * 1000)}", reader=True)
        data = self.call(
            "videoHb_doFlipDownTask",
            {
                "flipDownType": info.get("flipDownType") or 1,
                "accessScene": ACCESS,
                "autoPageDown": "1",
            },
            reader=True,
        )
        if not ok_busi(data):
            raise ApiError(f"阅读翻页失败: {fail_text(data)}", data.get("code"), data)
        coins = reward_coins(data)
        if coins:
            self.coins += coins
            print(f"阅读翻页：金币 x{coins}")
        return data

    def wait_and_flip(self, seconds: int, title: str, task: Dict[str, Any]) -> None:
        print(f"等待 {seconds} 秒：{title}")
        self.open_reader(task)
        deadline = time.time() + max(seconds, 0)
        info: Dict[str, Any] = {}
        config: Dict[str, Any] = {}
        try:
            info, config = self.load_flip()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"阅读翻页：{exc}")
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                return
            if info.get("hasNext") is True:
                started = int(time.time() * 1000)
                time.sleep(min(self.flip_wait(info, config), remain))
                if time.time() >= deadline:
                    return
                try:
                    data = self.do_flip(info, started)
                    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
                    if payload.get("hasNext") is False:
                        info["hasNext"] = False
                    else:
                        info, config = self.load_flip()
                except (ApiError, H5stError) as exc:
                    if "火爆" in str(exc):
                        raise
                    print(f"阅读翻页：{exc}")
                    info["hasNext"] = False
                continue
            time.sleep(remain)
            return

    def finish_browse(self, task: Dict[str, Any]) -> None:
        title = titled("阅读" if task_type(task) == TYPE_BROWSE else "浏览", task_name(task))
        status = task_status(task)
        if status == "2":
            print(f"{title}：已完成")
            return
        started = int(time.time() * 1000)
        reading = task_type(task) == TYPE_BROWSE
        if status == "0":
            if task_type(task) == TYPE_SCAN:
                self.zelda("acceptBrowseTask")
            accepted = self.accept(task)
            if not ok_busi(accepted):
                print(f"{title}：{fail_text(accepted)}")
                return
            wait = wait_seconds(task)
            if wait:
                if reading:
                    self.wait_and_flip(wait + BROWSE_EXTRA, title, task)
                else:
                    pause(wait + BROWSE_EXTRA, title)
            elif reading:
                self.open_reader(task)
        elif reading:
            self.open_reader(task)
        if reading:
            self.zelda("browseDiversion", f"{started},{int(time.time() * 1000)}", reader=True)
        data = self.done(task)
        if str(data.get("busiCode")) in ("8020", "8033") or "不足" in fail_text(data):
            wait = wait_seconds(task) or 10
            if reading:
                self.wait_and_flip(wait + BROWSE_EXTRA, title, task)
            else:
                pause(wait + BROWSE_EXTRA, title)
            if reading:
                self.zelda("browseDiversion", f"{started},{int(time.time() * 1000)}", reader=True)
            data = self.done(task)
        if not ok_busi(data):
            print(f"{title}：{fail_text(data)}")
            return
        self.note(title, data)

    def finish_simple(self, task: Dict[str, Any], action: str) -> None:
        title = titled(action, task_name(task))
        if task_status(task) == "2":
            print(f"{title}：已完成")
            return
        if task_type(task) == TYPE_CHECK:
            self.zelda("novelClockInTask")
        data = self.done(task)
        if not ok_busi(data):
            print(f"{title}：{fail_text(data)}")
            return
        self.note(title, data)

    def finish_kingkong(self, task: Dict[str, Any]) -> None:
        title = titled("访问", task_name(task))
        status = task_status(task)
        if status == "2":
            print(f"{title}：已完成")
            return
        if status == "0":
            url = str(task.get("url") or task.get("jump") or "")
            if url.startswith("http"):
                open_venue(url, self.user_agent, self.cookie, PAGE, 15)
                pause(3, title)
            rows = self.tasks()
            fresh = next(
                (
                    row
                    for row in rows
                    if str(row.get("assignmentId")) == str(task.get("assignmentId"))
                ),
                task,
            )
            if task_status(fresh) != "1":
                print(f"{title}：还不能领奖")
                return
            task = fresh
        data = self.done(task)
        if not ok_busi(data):
            print(f"{title}：{fail_text(data)}")
            return
        self.note(title, data)

    def do_tasks(self, rows: List[Dict[str, Any]]) -> None:
        for task in rows:
            if self.time_up(WITHDRAW_RESERVE):
                print("运行已到五分钟，后面的任务不做")
                return
            kind = task_type(task)
            name = task_name(task)
            try:
                if kind == TYPE_SIGN:
                    continue
                if kind in SKIP_TYPES:
                    if task_status(task) != "2":
                        print(f"{SKIP_TYPES[kind]} {name}：跳过")
                    continue
                if kind == TYPE_READ_PAGE:
                    continue
                if kind == TYPE_CHECK:
                    self.finish_simple(task, "打卡")
                    continue
                if kind == TYPE_KINGKONG:
                    self.finish_kingkong(task)
                    continue
                if kind == TYPE_WIDGET:
                    self.finish_widget(task)
                    continue
                if task_status(task) != "2":
                    print(f"{name}：跳过")
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"{name}：{exc}")

    def layer(self) -> Dict[str, Any]:
        data = self.call(
            "videoHb_newCustomerHbLayer",
            {"accessScene": ACCESS},
            reader=True,
        )
        if not ok_busi(data):
            raise ApiError(f"查询阅读失败: {fail_text(data)}", data.get("code"), data)
        payload = data.get("data")
        info = payload if isinstance(payload, dict) else {}
        if info.get("rpk"):
            self.rpk = str(info.get("rpk") or "")
        return info

    def flip_wait(self, info: Dict[str, Any], config: Dict[str, Any]) -> int:
        duration = as_int(info.get("duration"))
        if duration > 0:
            return duration + 1
        browse = as_int(config.get("browseTime"))
        if browse > 0:
            return browse + 1
        limit = as_int(config.get("contentLimitTime"))
        if limit > 0:
            return min(limit, 20) + 1
        return FLIP_WAIT_DEFAULT

    def read_coin_done(self, task: Optional[Dict[str, Any]]) -> bool:
        if not task:
            return False
        if task_status(task) == "2":
            return True
        need = max(as_int(task.get("needCnt")), 0)
        return need > 0 and as_int(task.get("cnt")) >= need

    def finish_read_coin(self, rows: List[Dict[str, Any]]) -> None:
        task = next((row for row in rows if task_type(row) == TYPE_READ_PAGE), None)
        if self.read_coin_done(task):
            print("看小说赚金币：已完成")
            return
        self.read_flip(task)
        rows = self.tasks()
        task = next((row for row in rows if task_type(row) == TYPE_READ_PAGE), None)
        if self.read_coin_done(task):
            print("看小说赚金币：已完成")
        elif task:
            print(
                f"看小说赚金币：{as_int(task.get('cnt'))}/{as_int(task.get('needCnt'))}"
            )

    def read_flip(self, task: Optional[Dict[str, Any]] = None) -> None:
        self.open_reader(task)
        try:
            info, config = self.load_flip()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"阅读翻页：{exc}")
            return
        if info.get("hasNext") is not True:
            print("阅读翻页：已完成")
            return
        done = 0
        while info.get("hasNext") is True and done < FLIP_LIMIT:
            if self.time_up(WITHDRAW_RESERVE):
                print("阅读翻页：剩下的时间留给提现")
                return
            started = int(time.time() * 1000)
            wait = min(self.flip_wait(info, config), max(int(self.remain() - WITHDRAW_RESERVE), 0))
            if wait <= 0:
                print("阅读翻页：剩下的时间留给提现")
                return
            time.sleep(wait)
            try:
                data = self.do_flip(info, started)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"阅读翻页：{exc}")
                return
            done += 1
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
            if payload.get("hasNext") is False:
                info["hasNext"] = False
                break
            try:
                info, config = self.load_flip()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"阅读翻页：{exc}")
                return
            if task and done % 5 == 0:
                rows = self.tasks()
                fresh = next(
                    (row for row in rows if task_type(row) == TYPE_READ_PAGE),
                    task,
                )
                if self.read_coin_done(fresh):
                    return
        if info.get("hasNext") is True:
            print("阅读翻页：今日次数未做完")

    def query_money(self) -> Dict[str, Any]:
        body = {
            "activitySource": "1",
            "realClient": self.client_name,
            "floatType": "1",
            "subPlayType": self.sub_play,
            "accessScene": ACCESS,
        }
        data = self.call("videoRedPacketHomePage_queryMoney", body)
        if not ok_busi(data):
            raise ApiError(f"查询现金失败: {fail_text(data)}", data.get("code"), data)
        return payload_of(data)

    def exchange_cash(self) -> None:
        try:
            money = self.query_money()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"兑换现金：{exc}")
            return
        coins = as_int(money.get("goldCoin"))
        cash = money.get("cash")
        print(f"当前金币 x{coins}，现金 {cash if cash not in (None, '') else 0} 元")
        data = self.call(
            "videoRedPacketHomePage_exchangeCash",
            {
                "activitySource": "1",
                "realClient": self.client_name,
                "accessScene": ACCESS,
            },
        )
        if str(data.get("busiCode")) == "8009":
            print("兑换现金：金币不足")
            return
        if not ok_busi(data):
            print(f"兑换现金：{fail_text(data)}")
            return
        payload = payload_of(data)
        got = payload.get("cash")
        if got not in (None, ""):
            print(f"兑换现金：{got} 元")
        else:
            print("兑换现金：已完成")

    def cash_home(self) -> Dict[str, Any]:
        data = self.call(
            "videoHbCw_homePage",
            {
                "floatType": 2,
                "activitySource": "1",
                "accessScene": ACCESS,
                "pageSource": "",
            },
        )
        if str(data.get("busiCode")) == "3":
            raise ApiError("尚未登录，登录后再提现", data.get("busiCode"), data)
        if not ok_busi(data):
            raise ApiError(f"查询提现失败: {fail_text(data)}", data.get("code"), data)
        return payload_of(data)

    def wait_cards(self, card: Dict[str, Any], page_time: Any) -> List[Dict[str, Any]]:
        data = self.call(
            "videoHbCw_waitDoCwCards",
            {
                "floatType": 2,
                "activitySource": "1",
                "bizTraceId": card.get("bizTraceId") or "",
                "pageTime": page_time or card.get("curDate") or "",
                "cardType": card.get("cardType"),
                "accessScene": ACCESS,
            },
        )
        if not ok_busi(data):
            raise ApiError(fail_text(data), data.get("code"), data)
        rows = payload_of(data).get("waitCards")
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def do_cash(self, card: Dict[str, Any]) -> Dict[str, Any]:
        return self.call(
            "videoHbCw_doCw",
            {
                "cardType": card.get("cardType"),
                "amount": card.get("amountStr") or card.get("amount"),
                "bizTraceId": card.get("bizTraceId") or "",
                "floatType": 2,
                "activitySource": "1",
            },
        )

    def withdraw(self) -> None:
        try:
            self.exchange_cash()
            self._bridge.goto(CASH_PAGE, CASH_PAGE_ID)
            home = self.cash_home()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"提现：{exc}")
            return
        floor = home.get("cwCardFloor") if isinstance(home.get("cwCardFloor"), dict) else {}
        cards = floor.get("cards") if isinstance(floor.get("cards"), list) else []
        now_ms = as_int(home.get("curDate")) or int(time.time() * 1000)
        balance = home.get("cashBalanceFloor") if isinstance(home.get("cashBalanceFloor"), dict) else {}
        if balance.get("amount") not in (None, ""):
            print(f"可提现金额 {balance.get('amount')} 元")
        pool: List[Dict[str, Any]] = []
        for card in cards:
            if not isinstance(card, dict) or not cash_card_ok(card, now_ms):
                continue
            try:
                waits = self.wait_cards(card, home.get("curDate"))
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"提现 {card_amount(card)} 元：{exc}")
                continue
            ready = []
            for row in waits:
                item = dict(row)
                if item.get("cardType") in (None, ""):
                    item["cardType"] = card.get("cardType")
                if not item.get("bizTraceId"):
                    item["bizTraceId"] = card.get("bizTraceId")
                if cash_card_ok(item, now_ms):
                    ready.append(item)
            if ready:
                pool.extend(ready)
            else:
                pool.append(card)
        pool.sort(key=card_amount, reverse=True)
        if not pool:
            print("提现：没有可提现档位")
            return
        for chosen in pool:
            amount = chosen.get("amountStr") or chosen.get("amount") or card_amount(chosen)
            data = self.do_cash(chosen)
            if not ok_busi(data):
                print(f"提现 {amount} 元：{fail_text(data)}")
                continue
            print(f"提现 {amount} 元：已完成")
            return
        print("提现：没有可提现档位")

    def run(self) -> None:
        self._deadline = time.time() + RUN_LIMIT
        try:
            self.load_board()
            rows = self.tasks()
            self.sign(rows)
            rows = self.tasks()
            self.do_tasks(rows)
            if not self.time_up(WITHDRAW_RESERVE):
                self.finish_read_coin(self.tasks())
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"任务失败，跳过该账号: {exc}")
        try:
            self.withdraw()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"提现：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：金币 x{self.coins}")
            save_script_earnings(self.cookie, self.beans)
            self.close()


def prefer_ios_accounts(accounts: List[Any]) -> List[Any]:
    """iOS 抓的号先跑，安卓号跟在后面。"""
    ios = [item for item in accounts if not item.is_android()]
    android = [item for item in accounts if item.is_android()]
    return ios + android


def main() -> None:
    notify(
        "任务耗时较长不进一键完成",
        "每个号运行五分钟以内，任务不全做。跑久了必黑。",
    )
    accounts = prefer_ios_accounts(ready_accounts())
    if not accounts:
        raise NoAccounts()
    failed = 0
    total = len(accounts)
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        print(f"\n======== 账号{index}/{total}：{name} ========")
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
                lambda cookie=cookie: NovelClient(cookie).run(),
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
