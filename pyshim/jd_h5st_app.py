# -*- coding: utf-8 -*-
"""h5st generator routed through the in-app WebView signer."""

import json

from edge_bridge import H5stError, _ask

DEFAULT_APP_ID = "j2y2p21v7jjyie25"
DEFAULT_PAGE = "https://pro.m.jd.com/mall/active/Md9FMi1pJXg2q7qc8CmE9FNYDS4/index.html"


class H5stApp:
    def __init__(self, script: str = "", node: str = "node", timeout: int = 90):
        self.script = script
        self.node = node
        self.timeout = timeout

    def sign(self, function_id: str, body: str = "{}", appid: str = "wh5",
             app_id: str = DEFAULT_APP_ID, client: str = "apple",
             client_version: str = "16.1.50", page_url: str = DEFAULT_PAGE,
             token: bool = True) -> str:
        data = _ask({
            "functionId": function_id,
            "appId": app_id,
            "appid": appid,
            "client": client,
            "clientVersion": client_version,
            "body": body,
            "t": "",
        })
        h5st = str(data.get("h5st") or "")
        if not h5st:
            raise H5stError("signer returned empty h5st")
        return h5st

    @staticmethod
    def describe(h5st: str) -> str:
        return h5st
