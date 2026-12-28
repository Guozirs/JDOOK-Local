# -*- coding: utf-8 -*-
'''
new Env('刷视频');
0 21 * * * jd_sssp.py
版本：20261224
'''
"""
刷视频：签到、打卡、访问和桌面组件，再刷一会儿视频领金币，结束后提到京东钱包。每个号运行五分钟以内。

数据来自 抓包/ios小说赚钱和刷视频.har。
页面 https://pro.m.jd.com/mall/active/3LdUeBmbQLYm1FK7rnv7E2tLuNLS/index.html
活动接口按苹果抓包走 POST https://api.m.jd.com/<functionId>，Cookie 是 pt_key。iOS 抓的号先跑，安卓号跟在后面。
表单 client=wh5，appid=video-redbag-h5，多数请求带 h5st。

1. 任务列表  videoRedPacketHomePage_info
2. 签到      videoHb_sign_cash
   body 是 {}。busiCode 2001 是今天已签。
3. 领取浏览  videoRedPacketHomePage_accept
4. 完成任务  videoRedPacketHomePage_done
   浏览 type 40。status 0 先领取，等 waitDuration 再加 2 秒后完成。
   完成 body 按抓包带 browseDoneTaskScene、isAdJump 和 browseDoneTaskFromReader。
   跳转 type 28 先发 diversionTask，再完成，然后打开 url。打卡 type 32 按 needCnt 做。
   还没到 nextClockInTime 就先做后面的任务，到时间再打卡。
   type 30 是列表里的横幅，没有任务编号，不做。
5. 桌面组件  type 34。先 accept，再打开抓包里的组件入口，然后完成。
   领取 body 带 accessScene=video、realClient 按账号系统、preTaskStep。
6. 邀请助力  type 29。页面 https://pro.m.jd.com/mall/active/3pF6sz6xNmmN3LX5AQGLmAEyhznr/index.html
   自己的助力码来自 videoHbFission_invitePage 的 qrcodeUrl，参数是 b、beneficiary、itemId、source。
   助力先 videoHbFission_assistRep，再刷 60 秒视频，再 videoHbFission_doAssist。
   第一个号助力作者，后续助力第一个号。不助力自己。账号权重上的号把自己的码上报服务器。
7. 连续看视频 type 20。先领取，刷视频期间按 waitDuration 到点完成。
8. 刷视频    video_videoList 取视频。content_feedsStream 在页面请求里会返回 no access。
             videoHb_newCustomerHbLayer
             videoHb_doFlipDownTask
   每个视频看 15 秒，加上随机误差，10 到 20 秒下翻一次领金币。刷视频用剩下的时间，给提现留出余量。
9. 风控    zeldaLink
   页面 zeldaOpenFlag 为 isOpen 时，签到、打卡、浏览和刷视频前先发。
   视频页签到用 signTask，打卡用 clockInTask，跳转用 diversionTask。失败只记下，后面的任务照做。
10. 兑换现金  videoRedPacketHomePage_queryMoney
             videoRedPacketHomePage_exchangeCash
11. 提现     页面 https://pro.m.jd.com/mall/active/3dc7hLktMo5bYGPQFgF3NHPT9ih4/index.html
             videoHbCw_homePage
             videoHbCw_waitDoCwCards
             videoHbCw_doCw
   现金档在 cwCardFloor.cards。cwStatus 0 且没有 buttonTip 才能提。点开后 waitCards 里再选金额最高的一档，提到京东钱包。

浏览、分享、关注、跳转、预约、短剧和打开阅读不做。单个任务失败继续下一个。
每个号从开跑起五分钟到点就停，先提现再结束。跑久了必黑。
金币只打印。奖励名称正好是京豆才计入。
页面仍用浏览器打开。签名和活动请求都从页面里发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import json
import os
import random
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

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
from proxy_pool import HotSkip, ProxyError, pool
from task_common import as_int, compact, open_venue, titled
from task_farm import load_invite_cache, note_invite_code

PAGE_ID = "3LdUeBmbQLYm1FK7rnv7E2tLuNLS"
PLAY_TYPE = "163"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?useractivity=1&isDiscoveryStandalonePage=0&playtype="
    + PLAY_TYPE
    + "&activitySource=1&usertype=1&handTipSwitch=true&subPlayType=-100"
    + "&accessScene=video&cacheWebView=true&preventPV=1&deviceLevel=1"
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
    "videoHbFission_invitePage": "c2163",
    "videoHbFission_assistList": "dfb76",
    "videoHbFission_doAssist": "2a189",
    "videoHbFission_assistRep": "e435d",
    "videoHbFission_assistPop": "c8271",
    "videoHbFission_assistCheck": "2a77e",
}
READER_FUNCS = {"videoHb_newCustomerHbLayer", "videoHb_doFlipDownTask"}
CONTENT_APPID = "content_H5"
CONTENT_VERSION = "1.0.0"
SEED_VIDEO = "1414892572"
CASH_FUNCS = {
    "videoHbCw_homePage",
    "videoHbCw_waitDoCwCards",
    "videoHbCw_doCw",
    "videoHbCw_myHbSummary",
}
WIDGET_HOME = (
    "https://video-short-cut-pro.pf.jd.com/?appName=%E4%BA%AC%E4%B8%9C%E8%A7%86%E9%A2%91"
    "&appIcon=https%3A%2F%2Fm.360buyimg.com%2Fimagetools%2Fjfs%2Ft1%2F307415%2F15%2F13966"
    "%2F11414%2F68654872F890c3f79%2F822df6b649a2b3e7.png"
)
WIDGET_PAGE_ID = "4N17ZoK9bQ1KgeBV5shB8whUi8hy"
WIDGET_INSTALL = (
    "https://pro.m.jd.com/mall/active/"
    + WIDGET_PAGE_ID
    + "/index.html?appId=178461626220001&migrateToMall=1&appType=4"
)
WIDGET_PLAY = "323"
WIDGET_SC_TP = "8"
WIDGET_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?useractivity=0&isDiscoveryStandalonePage=0&playtype="
    + PLAY_TYPE
    + "&activitySource=1&usertype=0&handTipSwitch=true&subPlayType="
    + WIDGET_PLAY
    + "&accessScene=video&redBagWidget=1&scTp=8"
)
ACCESS = "video"
RUN_LIMIT = 5 * 60
WITHDRAW_RESERVE = 45
WATCH_WAIT_MIN = 10
WATCH_WAIT_MAX = 20
ASSIST_WATCH = 60
ACTIVITY = "刷视频"
INVITE_CACHE = os.path.join("cache", "sssp_invite.json")
FISSION_ID = "3pF6sz6xNmmN3LX5AQGLmAEyhznr"
FISSION_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + FISSION_ID
    + "/index.html?has_native=0&source=0"
)
TRANSPARENT = '{"coinTag":"1","preId":"1320168719","startFlag":"coldStart"}'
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
TYPE_SCAN = 20
TYPE_SIGN = 21
TYPE_SHARE = 23
TYPE_FOLLOW = 24
TYPE_SECONDS = 25
TYPE_JUMP = 28
TYPE_FISSION = 29
TYPE_BANNER = 30
TYPE_RESERVE = 31
TYPE_CHECK = 32
TYPE_WIDGET = 34
TYPE_BROWSE = 40
TYPE_KINGKONG = 43
TYPE_DRAMA = 44
TYPE_READ_APP = 45
SKIP_TYPES = {
    TYPE_BROWSE: "浏览",
    TYPE_SECONDS: "浏览",
    TYPE_SHARE: "分享",
    TYPE_FOLLOW: "关注",
    TYPE_JUMP: "跳转",
    TYPE_RESERVE: "预约",
    TYPE_DRAMA: "短剧",
    TYPE_READ_APP: "打开阅读",
}
FALLBACK_BOARD = {
    "browseDoneTaskFromReader": "0",
    "browseDoneTaskFromReader_10": "0",
    "browseDoneTaskFromReader_11": "0",
    "browseDoneTaskFromReader_12": "0",
    "browseDoneTaskFromReader_13": "0",
    "browseDoneTaskFromReader_14": "0",
    "browseDoneTaskFromReader_15": "0",
    "browseDoneTaskFromReader_16": "0",
    "browseDoneTaskFromReader_17": "0",
    "browseDoneTaskFromReader_18": "0",
    "browseDoneTaskFromReader_19": "0",
    "browseDoneTaskFromReader_2": "0",
    "browseDoneTaskFromReader_20": "0",
    "browseDoneTaskFromReader_21": "0",
    "browseDoneTaskFromReader_22": "0",
    "browseDoneTaskFromReader_23": "0",
    "browseDoneTaskFromReader_24": "0",
    "browseDoneTaskFromReader_25": "0",
    "browseDoneTaskFromReader_26": "0",
    "browseDoneTaskFromReader_27": "0",
    "browseDoneTaskFromReader_28": "0",
    "browseDoneTaskFromReader_29": "0",
    "browseDoneTaskFromReader_3": "0",
    "browseDoneTaskFromReader_30": "0",
    "browseDoneTaskFromReader_31": "0",
    "browseDoneTaskFromReader_32": "0",
    "browseDoneTaskFromReader_33": "0",
    "browseDoneTaskFromReader_34": "0",
    "browseDoneTaskFromReader_35": "0",
    "browseDoneTaskFromReader_36": "0",
    "browseDoneTaskFromReader_37": "0",
    "browseDoneTaskFromReader_38": "0",
    "browseDoneTaskFromReader_39": "0",
    "browseDoneTaskFromReader_4": "0",
    "browseDoneTaskFromReader_40": "0",
    "browseDoneTaskFromReader_5": "0",
    "browseDoneTaskFromReader_6": "0",
    "browseDoneTaskFromReader_7": "0",
    "browseDoneTaskFromReader_8": "0",
    "browseDoneTaskFromReader_9": "0",
    "browseLeadTaskCode": "4XcQiN2TkVEh7kbXk1yRCnUdvMk",
    "browseLeadTaskCode_10": "3P7TRC3VNCGzXnUzxhh5sQyHueQN",
    "browseLeadTaskCode_11": "1mjuPHNBmS6MNW7pESjZVBo4Mw7",
    "browseLeadTaskCode_12": "2CTDwUjpujRawPbgKk8Vb6Qm3thL",
    "browseLeadTaskCode_13": "3tqEW4RZTRohC4bQn2T85TQ3LSa7",
    "browseLeadTaskCode_14": "iazVVCRJ3sqX7tGrbpyFhEPqX9r",
    "browseLeadTaskCode_15": "uEreiu9qsuCbKMo87T6dZt9TCEc",
    "browseLeadTaskCode_16": "2FaABYRRtpxXqjK12HJeeyMG3Ptz",
    "browseLeadTaskCode_17": "3zQNGRxgSKEgRfpL9ckDXNRvVHhC",
    "browseLeadTaskCode_18": "2vyHyRkckvRwG68fsEePsEqe4Wyj",
    "browseLeadTaskCode_19": "GnEWxetYMGSo9mh4uExNj2ucKsA",
    "browseLeadTaskCode_2": "2aAX5wf2hXMaYvkPosPGvFivj9XS",
    "browseLeadTaskCode_20": "2JvuFpDaxv8cuwsdiR2HbH4GhzCh",
    "browseLeadTaskCode_21": "3v2rLnPRnsq2m52pNaALZH3ivHqn",
    "browseLeadTaskCode_22": "3VXg9NWZtkSU9Drzx9Mqghqe1XrG",
    "browseLeadTaskCode_23": "2t6JNq4B59Rb76XtS867haFQ9XT8",
    "browseLeadTaskCode_24": "2gkbGx1tBL7PgYdUcvuVwC1c5KQi",
    "browseLeadTaskCode_25": "3198SQnnMyt7ja6s9JYMjswqQetY",
    "browseLeadTaskCode_26": "2uiHf82yPBcY9kh1mpMUJHsungXd",
    "browseLeadTaskCode_27": "3hifNZXAbXzzm44jWVDVKEni6Z4a",
    "browseLeadTaskCode_28": "3xarG7dGFMweF8ACJtSrbyxdL58M",
    "browseLeadTaskCode_29": "3Sh7L7L7RbEb5jBamETpAF8pJ3bH",
    "browseLeadTaskCode_3": "NJ5Bd2Es2PDU6eWNa9yHwxkpMHr",
    "browseLeadTaskCode_30": "UwuVHwUSKUdx5eSq6cxRD7wVC4t",
    "browseLeadTaskCode_31": "y3VaJSERSsAc1dcMP8YP3QTMGkP",
    "browseLeadTaskCode_32": "vY4uQd55Uf6JqdPXicUxy2PvwQd",
    "browseLeadTaskCode_33": "2iXkem8yeqqZSWSJPNPw96LWGi3e",
    "browseLeadTaskCode_34": "L2mLBDddkZDX8ZMFQi7creX8NkY",
    "browseLeadTaskCode_35": "AVTiPkEBhqFCCiwBynxFEuH6QT4",
    "browseLeadTaskCode_36": "Bd2LPtSJ4LqLex3fXrzFrNZ2VcU",
    "browseLeadTaskCode_37": "4KXtgEBhiVUmHLyYusacwvRnLvdM",
    "browseLeadTaskCode_38": "2TFbqEHkvDU4vv4y4onTb7YubFMg",
    "browseLeadTaskCode_39": "U1MVCCUyfg6KdEhm91d5joRfUXL",
    "browseLeadTaskCode_4": "3TTRMNr41AK9vDd5mFBBPRUKU7HT",
    "browseLeadTaskCode_40": "2J4dGNgidAkcypk5eEjBMLtLRtGN",
    "browseLeadTaskCode_5": "2GKdw1WGB66vDwkbeF5U6RhbTZGT",
    "browseLeadTaskCode_6": "2sgRHS56YDjfXQ1YAJY49gWAX3Tu",
    "browseLeadTaskCode_7": "2xmcqEt58AwAV6SeXrRVigYJbVoj",
    "browseLeadTaskCode_8": "4QVEnnSKGyeLJuJJiorXNwJfJHj8",
    "browseLeadTaskCode_9": "2E4jp8Kjek2JuY4PCGq3Vtn4AD11",
    "browseType": "1",
    "browseType_10": "2",
    "browseType_11": "1",
    "browseType_12": "1",
    "browseType_13": "2",
    "browseType_14": "1",
    "browseType_15": "1",
    "browseType_16": "1",
    "browseType_17": "2",
    "browseType_18": "2",
    "browseType_19": "2",
    "browseType_2": "1",
    "browseType_20": "2",
    "browseType_21": "2",
    "browseType_22": "2",
    "browseType_23": "2",
    "browseType_24": "2",
    "browseType_25": "2",
    "browseType_26": "2",
    "browseType_27": "2",
    "browseType_28": "2",
    "browseType_29": "2",
    "browseType_3": "1",
    "browseType_30": "2",
    "browseType_31": "2",
    "browseType_32": "2",
    "browseType_33": "2",
    "browseType_34": "2",
    "browseType_35": "2",
    "browseType_36": "2",
    "browseType_37": "2",
    "browseType_38": "2",
    "browseType_39": "2",
    "browseType_4": "2",
    "browseType_40": "2",
    "browseType_5": "2",
    "browseType_6": "2",
    "browseType_7": "2",
    "browseType_8": "1",
    "browseType_9": "1",
    "checkTaskCode": "UQyFX2h5RhLLvVtuMZ21TFERWPU",
    "dramaEpisodeTaskCode": "49hXjk8pzjfbhyMHejnrwDaFgatB",
    "fissionTaskCode": "34n9oeRqyfwkPRoeBNXDiBaJa32y",
    "jumpTaskCode": "JZxKL8PvwkABoc3XnyTxLyQnUFp",
    "jumpTaskCode_10": "2UB45Tbvh4H6mpQjpXZi9zpyE7eu",
    "jumpTaskCode_11": "wpRJu6bCQSAbcEqQXiBKXBcLcUw",
    "jumpTaskCode_2": "24gN3rWpCWJQKBCK2mrhbuwBX4g3",
    "jumpTaskCode_3": "3jYx88jEkUQnRMD8abT3Z6e5efB3",
    "jumpTaskCode_4": "y4W5nj1GHTSozKKpPadUKwwppBC",
    "jumpTaskCode_5": "3UzVLXePVuS5E81PkvVyE94FQvcP",
    "jumpTaskCode_6": "3Xfxq4YSgWxhHupTLDYGaTBYmP5W",
    "jumpTaskCode_7": "3cft4eztRFreJii6HdfsTC8myKcD",
    "jumpTaskCode_8": "EJycR2CBhoemq7jn137a3n3pQzk",
    "jumpTaskCode_9": "28pyTD1naaGy6GYXQcnPqzPoEUyX",
    "reserveTaskCode": "8wp9yDEaMHtkRvaxo2WxKUwxRu4",
    "scanTaskCode": "3XeiaUXJ2QtGuhYNnjox5DHwWdn1",
    "scanTaskCode_2": "4QJhrA7MDyNHLNsLw538KcznohBw",
    "scanTaskCode_3": "2UsgCYw338zFHx2LNMdxFJDzv3kg",
    "shortCutTaskCode": "4XMXyuYGziKQCRGF1LzmjTJzknYz",
    "signInTaskCode": "3iEo3dbSZGejXKwjQgLzuEc4sYak",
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


def video_play_type(page: str) -> str:
    query = parse_qs(urlparse(page).query)
    values = query.get("playtype") or query.get("playType") or []
    return str(values[0]) if values and values[0] else PLAY_TYPE


def url_sub_play_type(page: str) -> str:
    query = parse_qs(urlparse(page).query)
    values = query.get("subPlayType") or []
    return str(values[0]) if values and values[0] else "-100"


def parse_assist_code(raw: str) -> Dict[str, str]:
    """分享链接或缓存里的助力码，取出 b、beneficiary、itemId、source。"""
    text = unquote(str(raw or "")).strip()
    if not text:
        return {}
    query = text
    if "://" in text or text.startswith("?") or "b=" in text or "beneficiary=" in text:
        parsed = urlparse(text if "://" in text else ("https://x/?" + text.lstrip("?")))
        query = parsed.query or text
    values = parse_qs(query, keep_blank_values=True)
    out = {
        "b": str((values.get("b") or [""])[0] or "").strip(),
        "beneficiary": str((values.get("beneficiary") or [""])[0] or "").strip(),
        "itemId": str((values.get("itemId") or [""])[0] or "").strip(),
        "source": str((values.get("source") or [""])[0] or "").strip(),
    }
    if not out["b"] and "://" not in text and "=" not in text:
        out["b"] = text
    return out if out["b"] or out["beneficiary"] else {}


def pack_assist_code(parts: Dict[str, str]) -> str:
    """把助力参数收成缓存和服务器用的一串。"""
    chunks = []
    for key in ("b", "beneficiary", "itemId", "source"):
        value = str(parts.get(key) or "").strip()
        if value:
            chunks.append(f"{key}={value}")
    return "&".join(chunks)


def code_from_invite(payload: Dict[str, Any]) -> str:
    """invitePage 里自己的助力码。优先 qrcodeUrl，没有再扫带 b 的链接。"""
    candidates = [
        payload.get("qrcodeUrl"),
        payload.get("shareUrl"),
        payload.get("jcommand"),
    ]
    share = payload.get("shareInfo") if isinstance(payload.get("shareInfo"), dict) else {}
    candidates.append(share.get("url"))
    for item in candidates:
        parts = parse_assist_code(str(item or ""))
        packed = pack_assist_code(parts)
        if packed:
            return packed
    parts = {
        "b": str(payload.get("b") or "").strip(),
        "beneficiary": str(payload.get("beneficiary") or "").strip(),
        "itemId": str(payload.get("itemId") or "").strip(),
        "source": str(payload.get("source") or "0").strip(),
    }
    return pack_assist_code(parts)


def assist_page(parts: Dict[str, str]) -> str:
    query = pack_assist_code(
        {
            "b": parts.get("b") or "",
            "beneficiary": parts.get("beneficiary") or "",
            "itemId": parts.get("itemId") or "",
            "source": parts.get("source") or "1",
        }
    )
    return (
        "https://pro.m.jd.com/mall/active/"
        + FISSION_ID
        + "/index.html?has_native=0"
        + (("&" + query) if query else "")
    )


def same_assist(left: str, right: str) -> bool:
    a = parse_assist_code(left)
    b = parse_assist_code(right)
    if not a or not b:
        return bool(left) and left == right
    if a.get("b") and b.get("b"):
        return a.get("b") == b.get("b")
    return pack_assist_code(a) == pack_assist_code(b)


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
    start = 0
    while True:
        found = html.find(marker, start)
        if found < 0:
            return {}
        brace = html.find("{", found)
        if brace < 0:
            return {}
        try:
            data, _ = json.JSONDecoder().raw_decode(html[brace:])
        except json.JSONDecodeError:
            start = found + len(marker)
            continue
        if isinstance(data, dict) and data.get("signInTaskCode"):
            return data
        start = found + len(marker)


def code_index(name: str, prefix: str) -> str:
    if name == prefix:
        return "0"
    if name.startswith(prefix + "_"):
        return name.split("_", 1)[1] or "0"
    return "0"


def board_text(board: Dict[str, Any], prefix: str, index: str) -> str:
    if index == "0":
        return str(board.get(prefix) or "")
    return str(board.get(f"{prefix}_{index}") or "")


def list_params(
    board: Dict[str, Any], client: str, play: str, sub_play: str, sc_tp: str = ""
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    browse_type = {"0": str(board.get("browseType") or "2")}
    browse_from = {"0": "1" if str(board.get("browseDoneTaskFromReader") or "") == "1" else "0"}
    if "browseDoneTaskFromReader" not in board:
        browse_from["0"] = "0"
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
        ("reserveTaskCode", "31", {"subPlayType": sub_play, "scTp": ""}),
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
            index = code_index(key, prefix)
            if kind == "20":
                rows.append(
                    {
                        "type": "20",
                        "assignmentId": assignment,
                        "scanTaskCodeIndex": index,
                        "activitySource": "1",
                        "realClient": client,
                        "taskRewardType": "1",
                        "isUmc": "1",
                    }
                )
                break
            row = {
                "type": kind,
                "assignmentId": assignment,
                "activitySource": "1",
                "realClient": client,
                "floatType": "1",
            }
            row.update(extra)
            if kind == "28":
                row["jumpTaskCodeIndex"] = index
                row["appId"] = board_text(board, "jumpTaskAppId", index)
            if kind == "40":
                row["browseLeadTaskCodeIndex"] = index
                row["browseType"] = browse_type.get(index) or browse_type.get("0") or "2"
                row["browseDoneTaskFromReader"] = browse_from.get(index) or browse_from.get("0") or "0"
                row["appId"] = board_text(board, "browseLeadTaskAppId", index)
            rows.append(row)
            break
    return rows


class VideoClient:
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
        self.play = video_play_type(PAGE)
        self.sub_play = url_sub_play_type(PAGE)
        self.from_widget = ""
        self.sc_tp = ""
        self.board: Dict[str, Any] = dict(FALLBACK_BOARD)
        self.rpk = ""
        self._cash_eid = ""
        self._clock_wait_noted = False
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

    def content_call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self._bridge
            stamp = str(int(time.time() * 1000))
            body_text = compact(body)
            form = {
                "functionId": function_id,
                "appid": CONTENT_APPID,
                "body": body_text,
                "client": CLIENT,
                "clientVersion": CONTENT_VERSION,
                "t": stamp,
                "loginType": "2",
                "x-api-eid-token": self.eid_token,
            }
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
            "subPlayType": self.sub_play or "-100",
            "activitySource": "1",
            "playtype": self.play or PLAY_TYPE,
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
        if sign_task and task_status(sign_task) in ("1", "2"):
            print("签到：今天已签到")
            return
        self.zelda("signTask")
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
        body: Dict[str, Any] = {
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
        if kind == "40":
            body["browseType"] = task.get("browseType") or "1"
            body["isAdJump"] = str(task.get("isAdJump") or "1")
            body["browseDoneTaskFromReader"] = str(task.get("browseDoneTaskFromReader") or "1")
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
        self.play = video_play_type(page)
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
        jump = str(task.get("jumpLink") or task.get("url") or WIDGET_HOME)
        open_venue(jump if jump.startswith("http") else WIDGET_HOME, self.user_agent, self.cookie, PAGE, 15)
        open_venue(WIDGET_INSTALL, self.user_agent, self.cookie, PAGE, 15)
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

    def finish_browse(self, task: Dict[str, Any]) -> None:
        title = titled("浏览", task_name(task))
        status = task_status(task)
        if status == "2":
            print(f"{title}：已完成")
            return
        started = int(time.time() * 1000)
        if status == "0":
            if task_type(task) == TYPE_SCAN:
                self.zelda("acceptBrowseTask")
            accepted = self.accept(task)
            if not ok_busi(accepted):
                print(f"{title}：{fail_text(accepted)}")
                return
            url = str(task.get("url") or task.get("jump") or "")
            if url.startswith("http"):
                open_venue(url, self.user_agent, self.cookie, PAGE, 15)
            wait = wait_seconds(task)
            if wait:
                pause(wait + BROWSE_EXTRA, title)
        if task_type(task) == TYPE_BROWSE:
            self.zelda("browseDiversion", f"{started},{int(time.time() * 1000)}")
        data = self.done(task)
        if str(data.get("busiCode")) in ("8020", "8033") or "不足" in fail_text(data):
            wait = wait_seconds(task) or 10
            pause(wait + BROWSE_EXTRA, title)
            if task_type(task) == TYPE_BROWSE:
                self.zelda("browseDiversion", f"{started},{int(time.time() * 1000)}")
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
            self.zelda("clockInTask")
        data = self.done(task)
        if not ok_busi(data):
            print(f"{title}：{fail_text(data)}")
            return
        self.note(title, data)

    def finish_check(self, task: Dict[str, Any]) -> None:
        title = titled("打卡", task_name(task))
        if task_status(task) == "2":
            print(f"{title}：已完成")
            return
        need = max(as_int(task.get("needCnt")), 1)
        done_cnt = max(as_int(task.get("cnt")), 0)
        rounds = max(need - done_cnt, 1)
        for _ in range(rounds):
            nxt = as_int(task.get("nextClockInTime"))
            wait = int((nxt - int(time.time() * 1000)) / 1000) + 1 if nxt > 0 else 0
            if wait > 0:
                if not self._clock_wait_noted:
                    print(f"{title}：还没到时间，先做后面的任务")
                    self._clock_wait_noted = True
                return
            self.zelda("clockInTask")
            data = self.done(task)
            if not ok_busi(data):
                print(f"{title}：{fail_text(data)}")
                return
            self._clock_wait_noted = False
            self.note(title, data)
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
                return
            task = fresh

    def retry_check(self) -> None:
        """到点后再打卡。还没到时间就继续后面的事。"""
        try:
            rows = self.tasks()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"打卡：{exc}")
            return
        check = next((row for row in rows if task_type(row) == TYPE_CHECK), None)
        if check and task_status(check) != "2":
            self.finish_check(check)

    def finish_jump(self, task: Dict[str, Any], action: str) -> None:
        title = titled(action, task_name(task))
        status = task_status(task)
        if status == "2":
            print(f"{title}：已完成")
            return
        if status == "0" and task_type(task) != TYPE_JUMP:
            accepted = self.accept(task)
            if not ok_busi(accepted) and str(accepted.get("busiCode") or "") not in ("", "0"):
                print(f"{title}：{fail_text(accepted)}")
        url = str(task.get("url") or task.get("jump") or task.get("jumpLink") or "")
        if task_type(task) == TYPE_JUMP:
            self.zelda("diversionTask")
            data = self.done(task)
            if not ok_busi(data):
                print(f"{title}：{fail_text(data)}")
                return
            if url.startswith("http"):
                open_venue(url, self.user_agent, self.cookie, PAGE, 15)
            self.note(title, data)
            return
        if url.startswith("http"):
            open_venue(url, self.user_agent, self.cookie, PAGE, 15)
            pause(2, title)
        if task_type(task) == TYPE_RESERVE and task_status(task) == "2":
            self.zelda("reservationTask")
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

    def accept_watch(self, task: Dict[str, Any]) -> None:
        title = titled("浏览", task_name(task))
        status = task_status(task)
        if status == "2":
            print(f"{title}：已完成")
            return
        if status == "0":
            self.zelda("acceptBrowseTask")
            accepted = self.accept(task)
            if not ok_busi(accepted):
                print(f"{title}：{fail_text(accepted)}")
                return
        print(f"{title}：已领取，刷视频时一起完成")

    def finish_watch_tasks(self, elapsed: int) -> None:
        try:
            rows = self.tasks()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"连续看视频：{exc}")
            return
        for task in rows:
            if task_type(task) != TYPE_SCAN or task_status(task) == "2":
                continue
            wait = wait_seconds(task)
            if wait and elapsed < wait + BROWSE_EXTRA:
                continue
            title = titled("浏览", task_name(task))
            try:
                data = self.done(task)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"{title}：{exc}")
                continue
            if not ok_busi(data):
                print(f"{title}：{fail_text(data)}")
                continue
            self.note(title, data)
        self.retry_check()

    def do_tasks(self, rows: List[Dict[str, Any]]) -> None:
        for task in rows:
            if self.time_up(WITHDRAW_RESERVE):
                print("运行已到五分钟，后面的任务不做")
                return
            kind = task_type(task)
            name = task_name(task)
            try:
                if kind in (TYPE_SIGN, TYPE_BANNER, TYPE_FISSION) or not task.get("assignmentId"):
                    continue
                if kind in SKIP_TYPES:
                    if task_status(task) != "2":
                        print(f"{SKIP_TYPES[kind]} {name}：跳过")
                    continue
                if kind == TYPE_SCAN:
                    self.accept_watch(task)
                    continue
                if kind == TYPE_CHECK:
                    self.finish_check(task)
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
            raise ApiError(f"查询刷视频失败: {fail_text(data)}", data.get("code"), data)
        payload = data.get("data")
        info = payload if isinstance(payload, dict) else {}
        if info.get("rpk"):
            self.rpk = str(info.get("rpk") or "")
        return info

    def feeds(self, content_id: str, offset: str) -> List[Dict[str, Any]]:
        body: Dict[str, Any] = {
            "adid": "",
            "emojisChangeStatus": 0 if offset else 1,
            "extParam": compact({"transparentInfo": TRANSPARENT}),
            "id": content_id or "1320168719",
            "lat": 0,
            "lng": 0,
            "materialType": "11",
            "modeid": "1",
            "monitorSource": "videodetailApp",
            "offset": offset,
            "playtype": self.play,
            "projectid": "",
            "rec_broker": "",
            "referpageid": "",
            "short_video_template_version": "1.235.0",
            "storeLat": "39.944093",
            "storeLng": "116.482276",
            "style": "",
            "subPlayType": self.sub_play,
            "type": "11",
            "youthMode": False,
        }
        data = self.call("content_feedsStream", body, reader=True)
        rows = data.get("list")
        if not isinstance(rows, list):
            payload = data.get("data")
            rows = payload.get("list") if isinstance(payload, dict) else []
        out = self._video_rows(rows)
        if out:
            return out
        listed = self.content_call(
            "video_videoList",
            {
                "id": content_id or SEED_VIDEO,
                "monitorSource": "h5share",
            },
        )
        payload = listed.get("data")
        return self._video_rows(payload if isinstance(payload, list) else [])

    def _video_rows(self, rows: Any) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(rows, list):
            return out
        for row in rows:
            if not isinstance(row, dict):
                continue
            val = row.get("cardValue") if isinstance(row.get("cardValue"), dict) else row
            vid = str(val.get("id") or val.get("vid") or "")
            if not vid:
                continue
            play = val.get("playInfo") if isinstance(val.get("playInfo"), dict) else {}
            duration = as_int(play.get("videoDuration") or val.get("videoDuration") or val.get("duration"))
            out.append({"id": vid, "duration": duration or 15})
        return out

    def gold_coin(self, content_id: str, duration: int, count: int) -> Dict[str, Any]:
        return self.call(
            "videoHbGoldCoin_done",
            {
                "activitySource": "1",
                "contentId": content_id,
                "curVideoRewardCount": count,
                "jsLabel": "",
                "playType": self.play,
                "videoDuration": duration,
            },
            reader=True,
        )

    def flip_video(self, content_id: str, flip_type: Any) -> Dict[str, Any]:
        return self.call(
            "videoHb_doFlipDownTask",
            {
                "flipDownType": flip_type or 1,
                "accessScene": ACCESS,
                "autoPageDown": "0",
                "contentId": content_id,
            },
            reader=True,
        )

    def watch_videos(self) -> None:
        try:
            for task in self.tasks():
                if task_type(task) == TYPE_SCAN and task_status(task) != "2":
                    self.accept_watch(task)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"连续看视频：{exc}")
        try:
            payload = self.layer()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"刷视频：{exc}")
            payload = {}
        info = payload.get("flipDownInfo") if isinstance(payload.get("flipDownInfo"), dict) else {}
        watch_seconds = max(int(self.remain() - WITHDRAW_RESERVE), 0)
        if watch_seconds <= 0:
            print("刷视频：剩下的时间留给提现")
            return
        started = time.time()
        offset = ""
        queue: List[Dict[str, Any]] = []
        current_id = ""
        last_print = -1
        print(f"开始刷视频 {watch_seconds} 秒")
        last_watch_check = -1
        while True:
            elapsed = int(time.time() - started)
            if elapsed >= watch_seconds or self.time_up(WITHDRAW_RESERVE):
                break
            minute = elapsed // 60
            if minute != last_print:
                print(f"浏览 刷视频({elapsed}/{watch_seconds})：进行中")
                last_print = minute
            if minute != last_watch_check:
                self.finish_watch_tasks(elapsed)
                last_watch_check = minute
            if not queue:
                try:
                    queue = self.feeds(current_id, offset)
                except (ApiError, H5stError) as exc:
                    if "火爆" in str(exc):
                        raise
                    print(f"刷视频列表：{exc}")
                    queue = []
                if queue:
                    offset = str(as_int(offset) + 1) if offset else "2"
                else:
                    queue = [{"id": current_id or SEED_VIDEO, "duration": 15}]
            video = queue.pop(0)
            current_id = str(video.get("id") or current_id)
            remain = min(watch_seconds - int(time.time() - started), int(self.remain() - WITHDRAW_RESERVE))
            if remain <= 0:
                break
            wait = random.randint(WATCH_WAIT_MIN, WATCH_WAIT_MAX)
            pause(min(wait, remain), "刷视频")
            started_ms = int(time.time() * 1000)
            self.zelda("videoFlipDownTask", f"{started_ms},{int(time.time() * 1000)}", reader=True)
            try:
                flipped = self.flip_video(current_id, info.get("flipDownType") or 1)
                if ok_busi(flipped):
                    coins = reward_coins(flipped)
                    if coins:
                        self.coins += coins
                        print(f"浏览 刷视频({min(int(time.time() - started), watch_seconds)}/{watch_seconds})：金币 x{coins}")
                    info = flipped.get("data") if isinstance(flipped.get("data"), dict) else info
                elif "火爆" in fail_text(flipped):
                    raise ApiError(fail_text(flipped), flipped.get("code"), flipped)
                else:
                    print(f"刷视频下翻：{fail_text(flipped)}")
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"刷视频下翻：{exc}")
        elapsed = min(int(time.time() - started), watch_seconds)
        self.finish_watch_tasks(elapsed)
        self.retry_check()
        print(f"浏览 刷视频({elapsed}/{watch_seconds})：已完成")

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

    def fission_body(self, parts: Dict[str, str], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "floatType": 1,
            "source": parts.get("source") or "1",
            "itemId": parts.get("itemId") or "",
            "b": parts.get("b") or "",
            "beneficiary": parts.get("beneficiary") or "",
        }
        if extra:
            body.update(extra)
        return body

    def _report_invite(self, pin: str, saved: str) -> None:
        if not saved:
            return
        from author_tasks import author_owner, report_sssp_code

        if not author_owner(pin):
            return
        report_sssp_code(pin, saved)
        try:
            import author_tasks

            author_tasks._refresh_daily()
        except Exception:
            pass

    def remember_invite(self) -> str:
        """记下自己的助力码。缓存里已有就不再请求。权重号上报服务器。"""
        pin = str(getattr(self.profile, "pt_pin", "") or "")
        cached = load_invite_cache(INVITE_CACHE).get(pin, "")
        if cached:
            saved = note_invite_code(INVITE_CACHE, pin, cached)
            self._report_invite(pin, saved)
            return saved
        try:
            data = self.call("videoHbFission_invitePage", {"source": "0", "b": ""})
        except (ApiError, H5stError, HotSkip) as exc:
            print(f"邀请页：{exc}")
            return ""
        if str(data.get("busiCode")) == "3":
            print("邀请页：尚未登录")
            return ""
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        code = code_from_invite(payload)
        saved = note_invite_code(INVITE_CACHE, pin, code) if code or pin else ""
        self._report_invite(pin, saved)
        if not saved:
            print("邀请页：没有取到助力码")
        return saved

    def watch_assist(self, jump: str = "") -> None:
        """助力前刷 60 秒视频。有二跳地址就先打开。剩下的时间不够就按剩下的等。"""
        if jump.startswith("http"):
            open_venue(jump, self.user_agent, self.cookie, FISSION_PAGE, 15)
        wait = min(ASSIST_WATCH + BROWSE_EXTRA, max(int(self.remain() - WITHDRAW_RESERVE), 0))
        if wait <= 0:
            print("助力刷视频：剩下的时间留给提现")
            return
        pause(wait, "助力刷视频")

    def assist_one(self, label: str, code: str) -> Tuple[str, str]:
        parts = parse_assist_code(code)
        if not parts:
            return "fail", "助力码不完整"
        page = assist_page(parts)
        try:
            self._bridge.goto(page, FISSION_ID)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"助力 {label}：打开邀请页失败 {exc}")
        try:
            reported = self.call("videoHbFission_assistRep", self.fission_body(parts))
            report_text = fail_text(reported)
            if "自己" in report_text:
                return "self", report_text
            if any(word in report_text for word in ("已经", "已助力", "助力过", "帮过")):
                return "done", report_text
            if any(word in report_text for word in ("上限", "足够", "已满")):
                return "full", report_text
            jump = ""
            payload = reported.get("data") if isinstance(reported.get("data"), dict) else {}
            if str(reported.get("busiCode") or "") == "S0004":
                jump = str(payload.get("jumpUrl") or "")
            self.watch_assist(jump)
            done = self.call("videoHbFission_doAssist", self.fission_body(parts))
            done_text = fail_text(done)
            if str(done.get("busiCode") or "") == "S0004":
                again = done.get("data") if isinstance(done.get("data"), dict) else {}
                self.watch_assist(str(again.get("jumpUrl") or jump))
                done = self.call("videoHbFission_doAssist", self.fission_body(parts))
                done_text = fail_text(done)
            if "自己" in done_text:
                return "self", done_text
            if any(word in done_text for word in ("已经", "已助力", "助力过", "帮过")):
                return "done", done_text
            if any(word in done_text for word in ("上限", "足够", "已满")):
                return "full", done_text
            if ok_busi(done) or (
                str(done.get("code")) == "0" and str(done.get("busiCode") or "") not in ("S0004", "S0008", "3")
            ):
                payload = done.get("data") if isinstance(done.get("data"), dict) else {}
                if payload.get("member") is False and done_text not in ("成功", "已完成", ""):
                    return "fail", done_text or "助力未成功"
                return "ok", "已完成"
            if str(reported.get("code")) == "0" and str(reported.get("busiCode") or "0") in ("0", "") and payload.get("member"):
                return "ok", "已完成"
            return "fail", done_text or report_text or "失败"
        finally:
            try:
                self._bridge.goto(PAGE, PAGE_ID)
            except (ApiError, H5stError):
                pass

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "作者":
            return
        from author_tasks import note_author_assist

        note_author_assist(ACTIVITY, self.profile.pt_pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]], own: str) -> None:
        for label, code in pairs:
            if own and same_assist(code, own):
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                status, message = self.assist_one(label, code)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                print(f"助力 {label}：已完成")
                self._note_author(label, "ok", "已完成")
                continue
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)

    def run(self, index: int = 1, first_pin: str = "") -> None:
        self._deadline = time.time() + RUN_LIMIT
        try:
            self.load_board()
            rows = self.tasks()
            self.sign(rows)
            own = self.remember_invite()
            from author_tasks import author_open

            pin = str(getattr(self.profile, "pt_pin", "") or "")
            pairs = assist_targets(pin, author_open(ACTIVITY, index == 1), first_pin)
            if pairs:
                shown = "、".join(label for label, _code in pairs)
                print(f"助力顺序：{shown}")
            elif index > 1 and first_pin and not load_invite_cache(INVITE_CACHE).get(first_pin):
                print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            if not self.time_up(WITHDRAW_RESERVE):
                self.assist_many(pairs, own)
            rows = self.tasks()
            self.do_tasks(rows)
            self.retry_check()
            if not self.time_up(WITHDRAW_RESERVE):
                self.watch_videos()
            self.retry_check()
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


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力作者，后面的号助力第一个号。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = cache.get(pin, "")

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        if not code or code in seen or (own and same_assist(code, own)):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("作者", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, cache.get(first_pin, ""))
    return chosen


def main() -> None:
    notify(
        "第一个号助力作者，后续助力第一个号",
        "任务耗时较长不进一键完成",
        "每个号运行五分钟以内，任务不全做。跑久了必黑。",
    )
    accounts = prefer_ios_accounts(ready_accounts())
    if not accounts:
        raise NoAccounts()
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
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
                lambda cookie=cookie, index=index, first_pin=first_pin: VideoClient(cookie).run(
                    index, first_pin
                ),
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
