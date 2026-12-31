import io, os, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "app/src/main/java/com/jdook/local/WebEngine.java")
LOGIN = os.path.join(ROOT, "app/src/main/java/com/jdook/local/LoginActivity.java")
BRIDGE_PS = os.path.join(ROOT, "pyshim/edge_bridge.py")

HOOK_JS = r"""(function(){try{
  if (window.__jdNetHook) return; window.__jdNetHook = true;
  if (!window.__jdNet) window.__jdNet = [];
  if (typeof window.fetch === 'function' && !window.__farmNativeFetch) {
    try { window.__farmNativeFetch = window.fetch.bind(window); } catch (e) {}
  }
  var LIMIT = 80, TEXT_MAX = 60000, REQ_MAX = 8000, TOTAL_MAX = 1500000;
  var seq = 0;
  function abs(u) { try { return new URL(String(u), location.href).href; } catch (e) { return String(u || ''); } }
  function bucket() {
    try { if (window.top && window.top !== window) { if (!window.top.__jdNet) window.top.__jdNet = []; return window.top.__jdNet; } } catch (e) {}
    if (!window.__jdNet) window.__jdNet = [];
    return window.__jdNet;
  }
  function clip(s, n) { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) : s; }
  function isStatic(u) {
    try {
      var raw = String(u || '');
      if (raw.indexOf('blob:') === 0 || raw.indexOf('data:') === 0) return true;
      var path = raw.split('#')[0].split('?')[0].toLowerCase();
      if (/\.(js|mjs|css|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|eot|otf|mp4|mp3|m4a|webm|m3u8|map|wasm)$/.test(path)) return true;
      return false;
    } catch (e) { return false; }
  }
  function toText(b) {
    try {
      if (b == null) return '';
      if (typeof b === 'string') return b;
      if (typeof URLSearchParams !== 'undefined' && b instanceof URLSearchParams) return b.toString();
      if (typeof FormData !== 'undefined' && b instanceof FormData) {
        var parts = [];
        b.forEach(function(v, k) { parts.push(k + '=' + (typeof v === 'string' ? v : '[file]')); });
        return parts.join('&');
      }
      if (typeof b === 'object') { try { return JSON.stringify(b); } catch (e) {} }
      return String(b);
    } catch (e) { return ''; }
  }
  function push(rec) {
    try {
      rec.seq = ++seq;
      try {
        var arr = bucket();
        arr.push(rec);
        while (arr.length > LIMIT) arr.shift();
        var total = 0;
        for (var i = 0; i < arr.length; i++) total += String(arr[i].text || '').length + String(arr[i].req || '').length;
        while (total > TOTAL_MAX && arr.length > 1) {
          var gone = arr.shift();
          total -= String(gone.text || '').length + String(gone.req || '').length;
        }
      } catch (e) {}
      try { if (window.__jdEngine && window.__jdEngine.net) window.__jdEngine.net(JSON.stringify(rec)); } catch (e) {}
    } catch (e) {}
  }
  function mkRec(url, method, body, t0) {
    return { url: abs(url), method: String(method || 'GET').toUpperCase(), status: 0, req: clip(toText(body), REQ_MAX), text: '', ct: '', wl: '', t: t0 || Date.now(), dur: 0 };
  }
  function finish(rec, status, text, ct, wl) {
    try {
      if (isStatic(rec.url)) return;
      if (/^(image|audio|video|font)\//i.test(String(ct || ''))) return;
      rec.status = status || 0;
      rec.text = clip(text, TEXT_MAX);
      rec.ct = clip(ct, 80);
      rec.wl = clip(wl, 400);
      rec.dur = Math.max(0, Date.now() - rec.t);
      push(rec);
    } catch (e) {}
  }
  if (typeof window.fetch === 'function') {
    var origFetch = window.fetch;
    window.fetch = function(input, init) {
      var url = '', method = 'GET', body = null;
      try { url = typeof input === 'string' ? input : (input && input.url) || String(input); } catch (e) {}
      try { method = (init && init.method) || (input && input.method) || 'GET'; } catch (e) {}
      try { if (init && init.body != null) body = init.body; } catch (e) {}
      var rec = mkRec(url, method, body, Date.now());
      var p = origFetch.apply(this, arguments);
      try {
        p.then(function(resp) {
          try {
            var ct = '', wl = '';
            try { ct = resp.headers.get('content-type') || ''; } catch (e) {}
            try { wl = resp.headers.get('x-api-wl-message') || ''; } catch (e) {}
            resp.clone().text().then(function(text) { finish(rec, resp.status, text, ct, wl); })
              .catch(function() { finish(rec, resp.status, '', ct, wl); });
          } catch (e) {}
        }).catch(function() {});
      } catch (e) {}
      return p;
    };
  }
  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    var xOpen = window.XMLHttpRequest.prototype.open;
    var xSend = window.XMLHttpRequest.prototype.send;
    var xSetHdr = window.XMLHttpRequest.prototype.setRequestHeader;
    window.XMLHttpRequest.prototype.open = function(method, url) {
      try { this.__jdRec = mkRec(url, method, null, Date.now()); } catch (e) {}
      return xOpen.apply(this, arguments);
    };
    if (xSetHdr) {
      window.XMLHttpRequest.prototype.setRequestHeader = function(k, v) {
        try {
          if (this.__jdRec && this.__jdRec.ct === '') {
            var key = String(k || '').toLowerCase();
            if (key === 'content-type') this.__jdRec.ct = String(v || '');
          }
        } catch (e) {}
        return xSetHdr.apply(this, arguments);
      };
    }
    window.XMLHttpRequest.prototype.send = function(body) {
      var xhr = this;
      try {
        if (xhr.__jdRec) {
          xhr.__jdRec.req = clip(toText(body), REQ_MAX);
          xhr.__jdRec.t = Date.now();
        }
      } catch (e) {}
      try {
        xhr.addEventListener('loadend', function() {
          try {
            var rec = xhr.__jdRec;
            if (!rec || !rec.url) return;
            var text = '';
            try {
              if (!xhr.responseType || xhr.responseType === 'text') text = xhr.responseText;
              else if (xhr.responseType === 'json') text = JSON.stringify(xhr.response);
            } catch (e) {}
            var ct = '', wl = '';
            try { ct = xhr.getResponseHeader('content-type') || ''; } catch (e) {}
            try { wl = xhr.getResponseHeader('x-api-wl-message') || ''; } catch (e) {}
            finish(rec, xhr.status, text, ct || rec.ct, wl);
          } catch (e) {}
        });
      } catch (e) {}
      return xSend.apply(this, arguments);
    };
  }
  try {
    if (navigator && typeof navigator.sendBeacon === 'function') {
      var beacon = navigator.sendBeacon.bind(navigator);
      navigator.sendBeacon = function(url, data) {
        var ok = false;
        try { ok = beacon.apply(navigator, arguments); } catch (e) {}
        try { finish(mkRec(url, 'POST', data, Date.now()), 0, '', 'beacon', ''); } catch (e) {}
        return ok;
      };
    }
  } catch (e) {}
  function sweep() {
    try {
      var els = document.querySelectorAll('audio,video');
      for (var i = 0; i < els.length; i++) {
        try {
          var el = els[i];
          if (!el.muted) el.muted = true;
          try { el.defaultMuted = true; } catch (e1) {}
          try { el.autoplay = false; } catch (e1) {}
          if (!el.paused) el.pause();
        } catch (e1) {}
      }
    } catch (e) {}
  }
  function stopMedia(ev) {
    try {
      var t = ev && ev.target;
      if (t && t.tagName && (t.tagName === 'AUDIO' || t.tagName === 'VIDEO')) {
        t.muted = true;
        try { t.pause(); } catch (e) {}
      }
    } catch (e) {}
  }
  window.__jdMuteSweep = sweep;
  try {
    if (window.HTMLMediaElement && window.HTMLMediaElement.prototype) {
      window.HTMLMediaElement.prototype.play = function() {
        try { this.muted = true; this.pause(); } catch (e) {}
        return Promise.resolve();
      };
    }
  } catch (e) {}
  try {
    if (typeof window.Audio === 'function') {
      var OrigAudio = window.Audio;
      window.Audio = function(src) {
        var a = new OrigAudio(src);
        try { a.muted = true; a.autoplay = false; a.setAttribute('preload', 'none'); } catch (e) {}
        return a;
      };
    }
  } catch (e) {}
  try {
    var wrapAC = function(AC) {
      if (typeof AC !== 'function') return AC;
      var Wrapped = function() {
        var ctx = new (Function.prototype.bind.apply(AC, [null].concat(Array.prototype.slice.call(arguments))))();
        try { if (ctx && typeof ctx.suspend === 'function') ctx.suspend(); } catch (e) {}
        return ctx;
      };
      Wrapped.prototype = AC.prototype;
      try {
        AC.prototype.resume = function() {
          try { this.suspend(); } catch (e) {}
          return Promise.resolve();
        };
      } catch (e) {}
      return Wrapped;
    };
    if (window.AudioContext) window.AudioContext = wrapAC(window.AudioContext);
    if (window.webkitAudioContext) window.webkitAudioContext = wrapAC(window.webkitAudioContext);
  } catch (e) {}
  try {
    document.addEventListener('play', stopMedia, true);
    document.addEventListener('playing', stopMedia, true);
  } catch (e) {}
  try { document.addEventListener('DOMContentLoaded', sweep, true); } catch (e) {}
  try { window.addEventListener('load', sweep, true); } catch (e) {}
}catch(e){}})();
"""

MUTE_JS = r"""(function(){try{
  if (window.__jdMuteSweep) window.__jdMuteSweep();
  if (window.top && window.top !== window) { try { if (window.top.__jdMuteSweep) window.top.__jdMuteSweep(); } catch (e) {} }
}catch(e){}})();
"""

NEW_OPS = r"""    private static void clearNet() {
        synchronized (NET_BUFFER) {
            NET_BUFFER.clear();
        }
        try {
            evalValue("(() => { window.__jdNet = []; try { if (window.top && window.top !== window && window.top.__jdNet) window.top.__jdNet = []; } catch (e) {} return true; })()", 4000);
        } catch (Throwable ignored) {}
    }

    private static JSONArray collectNet() {
        JSONArray arr = new JSONArray();
        synchronized (NET_BUFFER) {
            for (int i = 0; i < NET_BUFFER.size(); i++) arr.put(NET_BUFFER.get(i));
        }
        if (arr.length() == 0) {
            try {
                Object v = evalValue("JSON.stringify(window.__jdNet || [])", 8000);
                if (v != null && v != JSONObject.NULL) arr = new JSONArray(String.valueOf(v));
            } catch (Throwable ignored) {}
        }
        return arr;
    }

    private static boolean urlMatches(String match, String url) {
        if (match.isEmpty()) return true;
        String u = url == null ? "" : url;
        if (match.startsWith("re:")) {
            try {
                return Pattern.compile(match.substring(3)).matcher(u).find();
            } catch (Throwable t) {
                return u.contains(match.substring(3));
            }
        }
        return u.contains(match);
    }

    private static JSONArray queryNet(String match, String method, long sinceMs, int limit, int maxBody, boolean withReq) throws Exception {
        JSONArray all = collectNet();
        List<JSONObject> hits = new ArrayList<>();
        for (int i = 0; i < all.length(); i++) {
            JSONObject rec = all.optJSONObject(i);
            if (rec == null) continue;
            if (rec.optLong("t", 0L) < sinceMs) continue;
            String m = rec.optString("method", "GET").toUpperCase();
            if (!method.isEmpty() && !method.equalsIgnoreCase(m)) continue;
            if (!urlMatches(match, rec.optString("url", ""))) continue;
            hits.add(rec);
        }
        Collections.sort(hits, (a, b) -> Long.compare(a.optLong("t", 0L), b.optLong("t", 0L)));
        int lim = Math.min(Math.max(limit, 1), NET_MAX_RECORDS);
        int from = Math.max(0, hits.size() - lim);
        int cap = Math.min(Math.max(maxBody, 1000), NET_TEXT_LIMIT);
        JSONArray out = new JSONArray();
        for (int i = from; i < hits.size(); i++) {
            JSONObject r = hits.get(i);
            String text = r.optString("text", "");
            String req = r.optString("req", "");
            if (text.length() > cap) text = text.substring(0, cap);
            if (req.length() > cap) req = req.substring(0, cap);
            JSONObject o = new JSONObject();
            o.put("url", r.optString("url", ""));
            o.put("method", r.optString("method", "GET"));
            o.put("status", r.optInt("status", 0));
            o.put("t", r.optLong("t", 0L));
            o.put("dur", r.optLong("dur", 0L));
            o.put("ct", r.optString("ct", ""));
            o.put("wl", r.optString("wl", ""));
            o.put("req", withReq ? req : "");
            o.put("post", withReq ? req : "");
            o.put("text", text);
            o.put("body", text);
            out.put(o);
        }
        return out;
    }

    private static JSONObject opListen(JSONObject in) throws Exception {
        String pageUrl = str(in, "url");
        String match = str(in, "match");
        String method = str(in, "method").toUpperCase();
        if (!isJrPage(pageUrl) && !isJdMallPage(pageUrl)) throw new Exception("页面地址不正确");
        if (match.length() < 2 || match.length() > 200 || match.contains(" ")) throw new Exception("没有指定接口");
        setJdCookies(str(in, "cookie"));
        clearNet();
        long loadedAt = System.currentTimeMillis();
        loadUrl(pageUrl);
        long waitMs = Math.min(Math.max(in.optLong("wait", 10000), 2000), 20000);
        long deadline = System.currentTimeMillis() + waitMs;
        while (System.currentTimeMillis() < deadline) {
            sleep(300);
            try {
                JSONArray rows = queryNet(match, method, loadedAt, 1, NET_TEXT_LIMIT, true);
                JSONObject rec = rows.optJSONObject(0);
                if (rec != null && (!rec.optString("text", "").isEmpty() || rec.optInt("status", 0) != 0)) {
                    JSONObject out = new JSONObject();
                    out.put("status", rec.optInt("status", 0));
                    out.put("text", rec.optString("text", ""));
                    out.put("wl", rec.optString("wl", ""));
                    out.put("url", rec.optString("url", ""));
                    out.put("method", rec.optString("method", "POST"));
                    out.put("post", rec.optString("req", ""));
                    return out;
                }
            } catch (Throwable ignored) {}
        }
        throw new Exception("没有等到领取接口");
    }

    private static JSONObject opSniff(JSONObject in) throws Exception {
        String url = str(in, "url");
        String match = str(in, "match");
        String method = str(in, "method").toUpperCase();
        int limit = Math.min(Math.max(in.optInt("limit", 40), 1), NET_MAX_RECORDS);
        int maxBody = Math.min(Math.max(in.optInt("body", 40000), 1000), NET_TEXT_LIMIT);
        boolean withReq = in.optBoolean("req", true);
        if (!url.isEmpty()) {
            if (!isJdMallPage(url) && !isJrPage(url)) throw new Exception("页面地址不正确");
            clearNet();
            setJdCookies(str(in, "cookie"));
            loadUrl(url);
            long wait = Math.min(Math.max(in.optLong("wait", 5000), 1000), 15000);
            long deadline = System.currentTimeMillis() + wait;
            if (match.isEmpty()) {
                sleep(wait);
            } else {
                while (System.currentTimeMillis() < deadline) {
                    sleep(400);
                    try {
                        if (queryNet(match, method, 0L, 1, 2000, false).length() > 0) break;
                    } catch (Throwable ignored) {}
                }
            }
        }
        JSONObject out = new JSONObject();
        out.put("rows", queryNet(match, method, 0L, limit, maxBody, withReq));
        return out;
    }
"""


def java_concat(name, js):
    lines = js.split("\n")
    out = ["    private static final String %s =" % name]
    for i, line in enumerate(lines):
        esc = line.replace("\\", "\\\\").replace('"', '\\"')
        prefix = "            " if i == 0 else "            + "
        suffix = ";" if i == len(lines) - 1 else ""
        out.append('%s"%s\\n"%s' % (prefix, esc, suffix))
    return "\n".join(out) + "\n"


def patch_web():
    s = io.open(WEB, encoding="utf-8").read()
    if "__jdNetHook" in s and "pushNet(" in s:
        print("WebEngine already patched, skip")
        return

    old = "import java.util.concurrent.atomic.AtomicInteger;\n"
    assert old in s
    s = s.replace(old, old + "import java.util.regex.Pattern;\n", 1)

    old = "    private static final AtomicInteger seq = new AtomicInteger(0);\n"
    assert old in s
    s = s.replace(old, old + """    private static final int NET_MAX_RECORDS = 120;
    private static final int NET_MAX_CHARS = 2000000;
    private static final int NET_TEXT_LIMIT = 65536;
    private static final int NET_REQ_LIMIT = 8192;
    private static final ArrayList<JSONObject> NET_BUFFER = new ArrayList<>();
""", 1)

    old = """                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view.evaluateJavascript(HOOK_JS, null);
                }
            }"""
    new = """                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view.evaluateJavascript(HOOK_JS, null);
                }
                view.evaluateJavascript(MUTE_JS, null);
                try {
                    view.evaluateJavascript(HOOK_JS, null);
                } catch (Throwable ignored) {
                }
            }"""
    # keep single HOOK_JS call: only add MUTE_JS
    new = """                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view.evaluateJavascript(HOOK_JS, null);
                }
                view.evaluateJavascript(MUTE_JS, null);
            }"""
    assert old in s
    s = s.replace(old, new, 1)

    old = """    private static void releaseWebViewOnMain() {
        if (active) return;
        WebView wv = webView;
        webView = null;
        paused = false;
        loading = false;
"""
    assert old in s
    s = s.replace(old, old + """        synchronized (NET_BUFFER) {
            NET_BUFFER.clear();
        }
""", 1)

    old = """    public static final class Bridge {
        @JavascriptInterface
        public void done(String id, String payload) {
            CompletableFuture<String> f = pending.remove(id);
            if (f != null) f.complete(payload);
        }
    }
"""
    assert old in s
    s = s.replace(old, """    public static final class Bridge {
        @JavascriptInterface
        public void done(String id, String payload) {
            CompletableFuture<String> f = pending.remove(id);
            if (f != null) f.complete(payload);
        }

        @JavascriptInterface
        public void net(String json) {
            pushNet(json);
        }
    }

    private static void pushNet(String json) {
        if (json == null || json.isEmpty()) return;
        try {
            JSONObject rec = new JSONObject(json);
            String text = rec.optString("text", "");
            if (text.length() > NET_TEXT_LIMIT) rec.put("text", text.substring(0, NET_TEXT_LIMIT));
            String req = rec.optString("req", "");
            if (req.length() > NET_REQ_LIMIT) rec.put("req", req.substring(0, NET_REQ_LIMIT));
            synchronized (NET_BUFFER) {
                NET_BUFFER.add(rec);
                int total = 0;
                for (int i = 0; i < NET_BUFFER.size(); i++) {
                    JSONObject r = NET_BUFFER.get(i);
                    total += r.optString("text", "").length() + r.optString("req", "").length();
                }
                while (NET_BUFFER.size() > NET_MAX_RECORDS
                        || (total > NET_MAX_CHARS && NET_BUFFER.size() > 1)) {
                    JSONObject gone = NET_BUFFER.remove(0);
                    total -= gone.optString("text", "").length() + gone.optString("req", "").length();
                }
            }
        } catch (Throwable ignored) {
        }
    }
""", 1)

    start = s.index("    private static JSONObject findNet(String match, boolean firstOnly, long sinceMs) throws Exception {")
    end = s.index("    private static JSONObject opEval(JSONObject in) throws Exception {")
    s = s[:start] + NEW_OPS + "\n" + s[end:]

    start = s.index("    private static final String HOOK_JS =")
    s = s[:start] + java_concat("HOOK_JS", HOOK_JS) + "\n" + java_concat("MUTE_JS", MUTE_JS) + "}\n"
    io.open(WEB, "w", encoding="utf-8", newline="\n").write(s)
    print("WebEngine patched")


def patch_login():
    s = io.open(LOGIN, encoding="utf-8").read()
    if "setMediaPlaybackRequiresUserGesture" in s:
        print("LoginActivity already patched, skip")
        return
    old = "        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);\n"
    assert old in s
    s = s.replace(old, old + "        s.setMediaPlaybackRequiresUserGesture(true);\n", 1)
    io.open(LOGIN, "w", encoding="utf-8", newline="\n").write(s)
    print("LoginActivity patched")


def patch_bridge():
    s = io.open(BRIDGE_PS, encoding="utf-8").read()
    if "def sniff(self, url: str, cookie: str, wait: int = 6000, match: str = \"\"" in s:
        print("edge_bridge already patched, skip")
        return
    old = """    def listen(self, url: str, match: str, cookie: str, wait: int = 10000) -> Dict[str, Any]:
        return _ask({"op": "listen", "url": url, "match": match, "cookie": cookie, "wait": wait})

    def sniff(self, url: str, cookie: str, wait: int = 6000) -> List[Dict[str, Any]]:
        rows = _ask({"op": "sniff", "url": url, "cookie": cookie, "wait": wait}).get("rows") or []
        return rows if isinstance(rows, list) else []
"""
    assert old in s
    new = """    def listen(
        self,
        url: str,
        match: str,
        cookie: str,
        wait: int = 10000,
        method: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"op": "listen", "url": url, "match": match, "cookie": cookie, "wait": wait}
        if method:
            payload["method"] = method
        return _ask(payload)

    def sniff(
        self,
        url: str,
        cookie: str,
        wait: int = 6000,
        match: str = "",
        method: str = "",
        limit: int = 40,
        body: int = 40000,
        req: bool = True,
    ) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"op": "sniff", "url": url, "cookie": cookie, "wait": wait, "limit": limit, "body": body, "req": req}
        if match:
            payload["match"] = match
        if method:
            payload["method"] = method
        rows = _ask(payload).get("rows") or []
        return rows if isinstance(rows, list) else []
"""
    s = s.replace(old, new, 1)
    io.open(BRIDGE_PS, "w", encoding="utf-8", newline="\n").write(s)
    print("edge_bridge patched")


if __name__ == "__main__":
    patch_web()
    patch_login()
    patch_bridge()
