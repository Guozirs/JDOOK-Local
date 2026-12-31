# -*- coding: utf-8 -*-
'''
new Env('零散小豆');
4 13 * * * jd_lsxd.py
版本：20261230
'''
"""
刮京豆频道点两个商品领京豆，厨房用品签到，PLUS 天天盲盒，PLUS 京豆商城签到卡。手机数码和京东京造也在这里试签到。

数据来自 Fiddler 抓包 零散小豆.har（2026-11-10）、厨房用品签到.har（2026-11-20）、签到助力补齐.har（2026-12-30）。

1. 点商品  comp_data_load / comp_data_interact     进度满 2 后 fnCode=receive，这次是 3 个京豆，见 utils/task_comp_click.py
2. 厨房签到 jxzy_active_querySign / drawSign       厨房用品频道，这次是 1 个京豆，见 utils/task_jxzy.py
3. 盲盒    bff_marketing_interaction_blindBox      scene=commonReceiveBlindBox，这次是 2 个京豆，见 utils/task_plus.py
4. 商城卡  bff_rightsCenter_interaction            京豆商城每日刮卡 actionType=100，这次是 5 个京豆，见 utils/task_plus.py
5. 手机数码、京东京造签到  页面上看不到签到入口。抓包里手机数码返回签到奖品库存不足，京东京造返回签到活动已结束。这里仍按同一套 jxzy 签到试一次，失败只打印，不跳过账号。

厨房助力是 jxzy_active_signHelp，h5st appId=f85a9。
签到查询 commonConfig.shareBabelChannel 是 ttt501。助力码是 helpTask.shareId，分享链接上的参数是 sign_share_id。
code=0 成功。3036 是今天已经帮过这位好友。3035 是不能给自己助力。
第一个号先助力服务器下发的助力码，其他的助力第一个号。不助力自己。
助力码按这次运行记在内存里，不读不写缓存文件。个人设置里的上报号取到自己的码后上报服务器。
助力没成功也继续后面的盲盒和刮卡。

JOY 游记签到已挪到 jd_joyyj.py。

点商品的进度由服务端按京豆频道瀑布流商品点击记数。脚本点 intelligentFeed 卡片，页面自己上报点击，然后再查进度。
商品任务的 token 是楼层里的正式环境值，actKey 优先读页面，读不到再用这次抓包的值。
签名和业务请求从对应活动页面发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Dict, Tuple

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    notify,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_comp_click import ProductClick
from task_jxzy import jxzy_call, sign_jxzy
from task_plus import open_blind_box, scratch_bean_card

BEAN_PAGE_ID = "4E1fFrgX1eGtWTc5KBNFzXMrh6xn"
KITCHEN_PAGE_ID = "FEtAd86BW8TpiRKshRZX8PPEjpo"
BLIND_PAGE_ID = "6w3mq3TEifS3Js7G6f41YLMJj8N"
MALL_PAGE_ID = "34reXyssCxRwPo1taDaPmoPwLLJt"
BEAN_PAGE = f"https://pro.m.jd.com/mall/active/{BEAN_PAGE_ID}/index.html?babelChannel=ttt109"
KITCHEN_PAGE = (
    f"https://pro.m.jd.com/mall/active/{KITCHEN_PAGE_ID}/index.html"
    "?mTabId=2H8G6a7JecjqHH3t1ZWSoJjPtziP&babelChannel=ttt408&embedMTab=1"
)
BLIND_PAGE = f"https://pro.m.jd.com/mall/active/{BLIND_PAGE_ID}/index.html"
MALL_PAGE = f"https://pro.m.jd.com/mall/active/{MALL_PAGE_ID}/index.html?babelChannel=ttt4"
PHONE_PAGE_ID = "8tHNdJLcqwqhkLNA8hqwNRaNu5f"
JINGZAO_PAGE_ID = "WFJKWrVftPmGdDENfVqJU8BCB5c"
PHONE_PAGE = (
    f"https://pro.m.jd.com/mall/active/{PHONE_PAGE_ID}/index.html"
    "?mTabId=8tHNdJLcqwqhkLNA8hqwNRaNu5f&babelChannel=ttt65&embedMTab=1"
)
JINGZAO_PAGE = (
    f"https://pro.m.jd.com/mall/active/{JINGZAO_PAGE_ID}/index.html"
    "?mTabId=WFJKWrVftPmGdDENfVqJU8BCB5c&babelChannel=ttt48&useFoldTab=1&embedMTab=1"
)
KITCHEN_CRAFT_ID = "6a6890eaa0c21743163fe444"
KITCHEN_TTT_ID = "ttt408"
SHARE_TTT = "ttt501"
PHONE_CRAFT_ID = "6b1914f240bfb2a4d0c95b35"
PHONE_TTT_ID = "ttt65"
JINGZAO_CRAFT_ID = "69b020d1ff1c5603295caf86"
JINGZAO_TTT_ID = "ttt48"
# 页面上看不到签到入口，零散小豆里仍试一次。
EXTRA_SIGNS = (
    ("签到 手机数码", PHONE_CRAFT_ID, PHONE_TTT_ID, PHONE_PAGE, PHONE_PAGE_ID),
    ("签到 京东京造", JINGZAO_CRAFT_ID, JINGZAO_TTT_ID, JINGZAO_PAGE, JINGZAO_PAGE_ID),
)
H5ST_HELP = "f85a9"
HELP_DONE = 3036
HELP_SELF = 3035

# 楼层 main.5320659f.js 里正式环境的 token。actKey 写在京豆频道页面的楼层参数里。
PRODUCT_TOKEN = "tcjYpMVHn2WiLCFVnucAp"
PRODUCT_ACT_KEY = "guekwbxmoemrcrrz8fdp3"

_live_codes: Dict[str, str] = {}


class ScatterBeanClient:
    def __init__(self, cookie: str, pin: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        self.pin = pin
        apply_device(self)
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self.share_id = ""
        self._bridge = EdgeBridge(self.user_agent, BEAN_PAGE, headless="接口会被判定为 403")

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def run(self, code: str = "", label: str = "") -> None:
        try:
            self.beans += ProductClick(
                self._bridge,
                self,
                BEAN_PAGE,
                BEAN_PAGE_ID,
                PRODUCT_TOKEN,
                PRODUCT_ACT_KEY,
                self.retries,
            ).run()
            self.beans += sign_jxzy(
                self._bridge,
                self,
                self.retries,
                KITCHEN_CRAFT_ID,
                KITCHEN_TTT_ID,
                KITCHEN_PAGE,
                KITCHEN_PAGE_ID,
                title="签到 厨房用品",
                signed_detail=False,
            )
            self.remember()
            if code:
                self.assist_one(label or code, code)
            self.beans += open_blind_box(self._bridge, self, self.retries, BLIND_PAGE, BLIND_PAGE_ID)
            self.beans += scratch_bean_card(self._bridge, self, self.retries, MALL_PAGE, MALL_PAGE_ID)
            self.try_extra_signs()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def try_extra_signs(self) -> None:
        for title, craft_id, ttt_id, page, marker in EXTRA_SIGNS:
            try:
                self.beans += sign_jxzy(
                    self._bridge,
                    self,
                    self.retries,
                    craft_id,
                    ttt_id,
                    page,
                    marker,
                    title=title,
                    signed_detail=False,
                )
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"{title}：{exc}")

    def remember(self) -> None:
        data = jxzy_call(
            self._bridge,
            self,
            self.retries,
            "jxzy_active_querySign",
            {"source": "jxzy", "craftId": KITCHEN_CRAFT_ID, "tttId": SHARE_TTT},
        )
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        task = info.get("helpTask") if isinstance(info.get("helpTask"), dict) else {}
        share = str(task.get("shareId") or "").strip()
        self.share_id = share
        if share:
            _live_codes[self.pin] = share
        from author_tasks import author_owner, report_lsxd_code

        if author_owner(self.pin) and share:
            report_lsxd_code(self.pin, share)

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
        data = jxzy_call(
            self._bridge,
            self,
            self.retries,
            "jxzy_active_signHelp",
            {
                "source": "jxzy",
                "craftId": KITCHEN_CRAFT_ID,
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

        note_author_assist("厨房用品", self.pin, status, reason, code=author_code())


def main() -> None:
    notify(
        "刮京豆频道点两个商品领京豆，厨房用品签到，再领 PLUS 盲盒和 PLUS 京豆商城签到卡。",
        "第一个号助力作者，其他的助力第一个号",
    )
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
        if author_open("厨房用品", index == 1):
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
                lambda cookie=cookie, name=name, code=code, label=label: ScatterBeanClient(cookie, name).run(code, label),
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
