package com.jdook.local;

import android.app.Activity;
import android.content.Context;
import android.graphics.Bitmap;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONArray;
import org.json.JSONObject;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;

/**
 * Hidden WebView that plays the role of JDOOOK's Node + Edge/CDP signer.
 * A real Chromium page on pro.m.jd.com loads JD's own js_security / m-tk / aar2
 * SDKs, signs h5st 5.3, produces x-api-eid-token and runs page fetches.
 */
public final class WebEngine {
    private static final String TAG = "JdookEngine";
    public static final String DEFAULT_PAGE =
            "https://pro.m.jd.com/mall/active/Md9FMi1pJXg2q7qc8CmE9FNYDS4/index.html";

    private static final Object LOCK = new Object();
    private static Handler main;
    private static Context app;
    private static WebView webView;
    private static LoadedHost host;
    private static volatile String currentUa = "";
    private static volatile boolean loading = false;
    private static volatile int finishCount = 0;
    private static WeakReference<Activity> hostActivity = null;
    private static volatile boolean active = false;
    private static volatile boolean paused = false;
    private static volatile long lastActiveAt = 0L;
    private static final long IDLE_PAUSE_MS = 10000L;
    private static final long IDLE_RELEASE_MS = 180000L;
    private static final Runnable IDLE_CHECK = WebEngine::idleCheck;
    private static final ConcurrentHashMap<String, CompletableFuture<String>> pending = new ConcurrentHashMap<>();
    private static final AtomicInteger seq = new AtomicInteger(0);
    private static final int NET_MAX_RECORDS = 120;
    private static final int NET_MAX_CHARS = 2000000;
    private static final int NET_TEXT_LIMIT = 65536;
    private static final int NET_REQ_LIMIT = 8192;
    private static final ArrayList<JSONObject> NET_BUFFER = new ArrayList<>();
    private static final Set<String> COOKIE_URLS = new HashSet<>(Arrays.asList(
            "https://api.m.jd.com/", "https://pro.m.jd.com/", "https://h5static.m.jd.com/",
            "https://www.jd.com/", "https://m.jd.com/", "https://plogin.m.jd.com/",
            "https://home.m.jd.com/", "https://item.m.jd.com/", "https://item.jd.com/",
            "https://comment.m.jd.com/", "https://lps.jd.com/", "https://pages.jd.com/",
            "https://jr.jd.com/", "https://jrm.jd.com/", "https://u.jd.com/"
    ));

    private WebEngine() {}

    private static final class LoadedHost {
        final Activity activity;
        LoadedHost(Activity a) { this.activity = a; }
    }

    // ------------------------------------------------------------------ setup

    /** Called from Activity.onCreate/onResume on the UI thread. The WebView is created lazily on first use. */
    public static void init(Activity activity) {
        if (activity == null) return;
        if (Looper.myLooper() != Looper.getMainLooper()) {
            new Handler(Looper.getMainLooper()).post(() -> init(activity));
            return;
        }
        app = activity.getApplicationContext();
        if (main == null) main = new Handler(Looper.getMainLooper());
        hostActivity = new WeakReference<>(activity);
        host = new LoadedHost(activity);
        if (webView != null) attach(activity, webView);
    }

    private static void attach(Activity activity, WebView wv) {
        try {
            ViewGroup content = activity.findViewById(android.R.id.content);
            if (content == null) return;
            if (wv.getParent() == content) return;
            if (wv.getParent() instanceof ViewGroup) {
                ((ViewGroup) wv.getParent()).removeView(wv);
            }
            int w = dp(activity, 412);
            int h = dp(activity, 892);
            FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(w, h);
            lp.gravity = Gravity.TOP | Gravity.START;
            // index 0: behind the activity's own (opaque) content; HiddenWebView does not consume touches
            wv.setClickable(false);
            wv.setFocusable(false);
            wv.setFocusableInTouchMode(false);
            content.addView(wv, 0, lp);
        } catch (Throwable t) {
            Log.w(TAG, "attach failed", t);
        }
    }

    private static int dp(Context ctx, int value) {
        return Math.round(value * ctx.getResources().getDisplayMetrics().density);
    }

    /** Visible and full-size so Chromium keeps rendering, but never intercepts touches. */
    private static final class HiddenWebView extends WebView {
        HiddenWebView(Context context) { super(context); }

        @Override
        public boolean dispatchTouchEvent(android.view.MotionEvent ev) {
            return false;
        }

        @Override
        public boolean onTouchEvent(android.view.MotionEvent ev) {
            return false;
        }
    }

    private static WebView ensureWebViewOnMain() {
        if (webView != null) return webView;
        Context ctx = app;
        WebView wv = new HiddenWebView(ctx);
        WebSettings s = wv.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setSupportMultipleWindows(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        String defaultUa = s.getUserAgentString();
        if (!currentUa.isEmpty()) s.setUserAgentString(currentUa);
        else currentUa = defaultUa;

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(wv, true);

        wv.addJavascriptInterface(new Bridge(), "__jdEngine");

        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            try {
                WebViewCompat.addDocumentStartJavaScript(wv, HOOK_JS, Collections.singleton("*"));
            } catch (Throwable t) {
                Log.w(TAG, "addDocumentStartJavaScript failed", t);
            }
        }

        wv.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                loading = true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                loading = false;
                finishCount++;
                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view.evaluateJavascript(HOOK_JS, null);
                }
                view.evaluateJavascript(MUTE_JS, null);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return false;
            }
        });
        webView = wv;
        paused = false;
        Activity act = hostActivity == null ? null : hostActivity.get();
        if (act != null && !act.isDestroyed() && !act.isFinishing()) {
            attach(act, wv);
        }
        return wv;
    }

    private static void resumeEngine() throws Exception {
        if (webView == null) {
            paused = false;
            return;
        }
        if (!paused) return;
        runOnMainSync(() -> {
            WebView wv = webView;
            if (wv == null) {
                paused = false;
                return;
            }
            try {
                wv.setVisibility(View.VISIBLE);
                wv.onResume();
            } catch (Throwable t) {
                Log.w(TAG, "resume failed", t);
            }
            paused = false;
        }, 3000);
    }

    private static void scheduleIdle() {
        Handler h = main;
        if (h == null) return;
        h.removeCallbacks(IDLE_CHECK);
        h.postDelayed(IDLE_CHECK, IDLE_PAUSE_MS);
    }

    private static void idleCheck() {
        if (active) return;
        WebView wv = webView;
        if (wv == null) return;
        long idle = System.currentTimeMillis() - lastActiveAt;
        if (idle < IDLE_PAUSE_MS) {
            scheduleIdle();
            return;
        }
        if (!paused) {
            try {
                wv.onPause();
            } catch (Throwable t) {
                Log.w(TAG, "idle pause failed", t);
            }
            try {
                wv.setVisibility(View.INVISIBLE);
            } catch (Throwable ignored) {
            }
            paused = true;
        }
        if (idle >= IDLE_RELEASE_MS) {
            releaseWebViewOnMain();
        } else if (main != null) {
            main.postDelayed(IDLE_CHECK, Math.max(1000L, IDLE_RELEASE_MS - idle));
        }
    }

    private static void releaseWebViewOnMain() {
        if (active) return;
        WebView wv = webView;
        webView = null;
        paused = false;
        loading = false;
        synchronized (NET_BUFFER) {
            NET_BUFFER.clear();
        }
        if (wv == null) return;
        try {
            wv.stopLoading();
        } catch (Throwable ignored) {
        }
        try {
            if (wv.getParent() instanceof ViewGroup) {
                ((ViewGroup) wv.getParent()).removeView(wv);
            }
        } catch (Throwable ignored) {
        }
        try {
            CookieManager.getInstance().flush();
        } catch (Throwable ignored) {
        }
        try {
            wv.clearCache(true);
        } catch (Throwable t) {
            Log.w(TAG, "idle clearCache failed", t);
        }
        try {
            wv.destroy();
        } catch (Throwable t) {
            Log.w(TAG, "idle release failed", t);
        }
    }

    public static final class Bridge {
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

    // ------------------------------------------------------------------ public API

    public static void setUserAgent(String ua) {
        if (ua == null) ua = "";
        ua = ua.trim();
        if (ua.isEmpty()) return;
        if (ua.equals(currentUa)) return;
        currentUa = ua;
        final String target = ua;
        try {
            runOnMainSync(() -> {
                WebView wv = ensureWebViewOnMain();
                wv.getSettings().setUserAgentString(target);
            }, 3000);
        } catch (Throwable t) {
            Log.w(TAG, "setUserAgent failed", t);
        }
    }

    /** Main entry, called from Python (Chaquopy). Returns a JSON string. */
    public static String ask(String jsonText) {
        synchronized (LOCK) {
            JSONObject err = new JSONObject();
            active = true;
            if (main != null) main.removeCallbacks(IDLE_CHECK);
            try {
                resumeEngine();
                ensureReady();
                JSONObject req = new JSONObject(jsonText);
                String op = req.optString("op", "sign");
                JSONObject out;
                switch (op) {
                    case "eid": out = opEid(req); break;
                    case "aar": out = opAar(req); break;
                    case "fetch": out = opFetch(req); break;
                    case "goto": out = opGoto(req); break;
                    case "page": out = opPage(req); break;
                    case "sniff": out = opSniff(req); break;
                    case "open": out = opOpen(req); break;
                    case "listen": out = opListen(req); break;
                    case "eval": out = opEval(req); break;
                    default: out = opSign(req); break;
                }
                return out.toString();
            } catch (Throwable t) {
                try {
                    String msg = t.getMessage();
                    if (msg == null || msg.isEmpty()) msg = t.getClass().getSimpleName();
                    err.put("error", msg);
                } catch (Throwable ignored) {
                    return "{\"error\":\"engine error\"}";
                }
                return err.toString();
            } finally {
                active = false;
                lastActiveAt = System.currentTimeMillis();
                scheduleIdle();
            }
        }
    }

    // ------------------------------------------------------------------ helpers

    private static void runOnMainSync(Runnable r, long timeoutMs) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            r.run();
            return;
        }
        if (main == null) main = new Handler(Looper.getMainLooper());
        CompletableFuture<Void> f = new CompletableFuture<>();
        main.post(() -> {
            try { r.run(); f.complete(null); }
            catch (Throwable t) { f.completeExceptionally(t); }
        });
        f.get(timeoutMs, TimeUnit.MILLISECONDS);
    }

    private static void ensureReady() throws Exception {
        if (app == null) throw new IllegalStateException("WebEngine 未初始化");
        if (webView == null) {
            runOnMainSync(WebEngine::ensureWebViewOnMain, 8000);
        }
    }

    private static void loadUrl(String url) throws Exception {
        final String u = url;
        loading = true;
        runOnMainSync(() -> {
            try {
                WebView wv = ensureWebViewOnMain();
                wv.stopLoading();
                wv.loadUrl(u);
            } catch (Throwable t) {
                loading = false;
                throw t;
            }
        }, 5000);
    }

    private static String currentUrl() {
        try {
            final String[] box = new String[1];
            runOnMainSync(() -> box[0] = webView == null ? "" : String.valueOf(webView.getUrl()), 3000);
            String u = box[0];
            if (u == null || "null".equals(u)) return "";
            return u;
        } catch (Throwable t) {
            return "";
        }
    }

    private static void ensurePage() throws Exception {
        String u = currentUrl();
        if (u.startsWith("https://") || u.startsWith("http://")) {
            if (!loading) return;
            long deadline = System.currentTimeMillis() + 14000;
            while (loading && System.currentTimeMillis() < deadline) Thread.sleep(120);
            return;
        }
        int before = finishCount;
        loadUrl(DEFAULT_PAGE);
        long deadline = System.currentTimeMillis() + 20000;
        while (System.currentTimeMillis() < deadline) {
            Thread.sleep(150);
            String cur = currentUrl();
            if (!loading && finishCount > before && cur.startsWith("https://")) return;
            if (!loading && cur.startsWith("https://")) return;
        }
        // default activity page may be offline/redirected; any pro.m.jd.com page is enough for origin
        loadUrl("https://pro.m.jd.com/");
        deadline = System.currentTimeMillis() + 12000;
        while (System.currentTimeMillis() < deadline) {
            Thread.sleep(150);
            String cur = currentUrl();
            if (!loading && cur.startsWith("https://")) return;
        }
        throw new Exception("页面还没准备好");
    }

    private static String wrapper(String id, String body) {
        return "(function(){var __id=" + JSONObject.quote(id) + ";"
                + "function __send(o){try{__jdEngine.done(__id, JSON.stringify(o));}catch(e){}}"
                + "(async function(){try{var __v=await (async function(){"
                + body
                + "\n})();__send({ok:true,value:(typeof __v==='undefined'?null:__v)});}"
                + "catch(e){__send({ok:false,error:String(e&&e.message?e.message:e)});}})();})();";
    }

    /** Run JS body inside an async function (may use await and return). Returns parsed JSON payload. */
    private static JSONObject evalRaw(String body, long timeoutMs) throws Exception {
        ensureReady();
        String id = "r" + seq.incrementAndGet() + "_" + Long.toHexString(System.nanoTime());
        CompletableFuture<String> fut = new CompletableFuture<>();
        pending.put(id, fut);
        final String js = wrapper(id, body);
        try {
            runOnMainSync(() -> {
                WebView wv = ensureWebViewOnMain();
                wv.evaluateJavascript(js, null);
            }, 6000);
        } catch (Throwable t) {
            pending.remove(id);
            throw new Exception("浏览器执行失败: " + t);
        }
        String payload;
        try {
            payload = fut.get(timeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException te) {
            pending.remove(id);
            throw new Exception("页面脚本超时");
        } catch (Exception e) {
            pending.remove(id);
            throw new Exception("浏览器执行失败: " + e.getMessage());
        }
        JSONObject obj = new JSONObject(payload);
        if (!obj.optBoolean("ok", false)) {
            String msg = obj.optString("error", "浏览器执行失败");
            if (msg == null || msg.isEmpty()) msg = "浏览器执行失败";
            throw new Exception(msg);
        }
        return obj;
    }

    private static Object evalValue(String expr, long timeoutMs) throws Exception {
        String body = "let __v = eval(" + JSONObject.quote(expr) + ");"
                + "if (__v && typeof __v.then === 'function') __v = await __v;"
                + "return __v;";
        JSONObject obj = evalRaw(body, timeoutMs);
        return obj.opt("value");
    }

    private static String evalString(String expr, long timeoutMs) throws Exception {
        Object v = evalValue(expr, timeoutMs);
        if (v == null || v == JSONObject.NULL) return "";
        return String.valueOf(v);
    }

    private static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException ignored) {}
    }

    private static String str(JSONObject o, String key) {
        if (o == null) return "";
        if (o.isNull(key)) return "";
        return o.optString(key, "");
    }

    private static String buildPageArg(JSONObject in) throws Exception {
        JSONObject arg = new JSONObject();
        arg.put("functionId", in.opt("functionId"));
        arg.put("appId", in.opt("appId"));
        arg.put("appid", in.opt("appid"));
        Object client = in.has("client") ? in.opt("client") : "ios";
        arg.put("client", client == null || client == JSONObject.NULL ? "" : String.valueOf(client));
        Object cv = in.has("clientVersion") ? in.opt("clientVersion") : "16.1.50";
        arg.put("clientVersion", cv == null || cv == JSONObject.NULL ? "" : String.valueOf(cv));
        arg.put("body", in.opt("body"));
        Object t = in.has("t") ? in.opt("t") : String.valueOf(System.currentTimeMillis());
        arg.put("t", t == null || t == JSONObject.NULL ? "" : String.valueOf(t));
        return arg.toString();
    }

    private static final String PREPARE_JS =
            "window.__farmSigners = window.__farmSigners || {};\n"
            + "async function farmAttach(src, failText) {\n"
            + "  const parent = await new Promise((resolve) => {\n"
            + "    const found = () => document.head || document.documentElement;\n"
            + "    if (found()) return resolve(found());\n"
            + "    const timer = setInterval(() => {\n"
            + "      const node = found();\n"
            + "      if (!node) return;\n"
            + "      clearInterval(timer);\n"
            + "      resolve(node);\n"
            + "    }, 200);\n"
            + "    setTimeout(() => { clearInterval(timer); resolve(null); }, 5000);\n"
            + "  });\n"
            + "  if (!parent) throw new Error('页面还没准备好');\n"
            + "  await new Promise((resolve, reject) => {\n"
            + "    const s = document.createElement('script');\n"
            + "    const timer = setTimeout(() => reject(new Error(failText)), 8000);\n"
            + "    s.src = src;\n"
            + "    s.onload = () => { clearTimeout(timer); resolve(); };\n"
            + "    s.onerror = () => { clearTimeout(timer); reject(new Error(failText)); };\n"
            + "    parent.appendChild(s);\n"
            + "  });\n"
            + "}\n"
            + "if (typeof ParamsSignMain !== 'function') {\n"
            + "  await farmAttach('https://storage.360buyimg.com/webcontainer/main/js_security_v3_main_0.1.8.js?v=20261028', '签名脚本加载失败');\n"
            + "}\n"
            + "if (typeof getJsToken !== 'function') {\n"
            + "  await farmAttach('https://storage.360buyimg.com/fpjs/m-tk-async.js', '设备令牌脚本加载失败');\n"
            + "}\n";

    // ------------------------------------------------------------------ ops

    private static JSONObject opSign(JSONObject in) throws Exception {
        ensurePage();
        final String arg = buildPageArg(in);
        String body = PREPARE_JS
                + "const input = " + arg + ";\n"
                + "const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(input.body));\n"
                + "const hex = [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');\n"
                + "if (!window.__farmSigners[input.appId]) {\n"
                + "  window.__farmSigners[input.appId] = new ParamsSignMain({ appId: input.appId, debug: false, preRequest: false });\n"
                + "}\n"
                + "const signer = window.__farmSigners[input.appId];\n"
                + "const params = { functionId: input.functionId, appid: input.appid, body: hex };\n"
                + "if (input.client) params.client = input.client;\n"
                + "if (input.clientVersion) params.clientVersion = input.clientVersion;\n"
                + "if (input.t) params.t = input.t;\n"
                + "let signed = await signer.sign(params);\n"
                + "for (let i = 0; i < 20; i++) {\n"
                + "  const tk = String(signed && signed.h5st || '').split(';')[3] || '';\n"
                + "  if (tk.startsWith('tk03')) break;\n"
                + "  await new Promise((r) => setTimeout(r, 300));\n"
                + "  signed = await signer.sign(params);\n"
                + "}\n"
                + "return String(signed && signed.h5st || '');\n";
        JSONObject res = evalRaw(body, 45000);
        String h5st = String.valueOf(res.opt("value"));
        if (h5st == null || "null".equals(h5st) || h5st.isEmpty()
                || h5st.split(";", -1).length <= 5 || !h5st.contains("5.3")) {
            throw new Exception("浏览器没有返回 h5st 5.3");
        }
        String[] parts = h5st.split(";", -1);
        if (parts.length <= 5 || !"5.3".equals(parts[5])) {
            throw new Exception("浏览器没有返回 h5st 5.3");
        }
        JSONObject out = new JSONObject();
        out.put("h5st", h5st);
        return out;
    }

    private static JSONObject opEid(JSONObject in) throws Exception {
        ensurePage();
        // needWg=false: 调用方已有本机设备级 wg-sdk-token，只取 eid，拿到 jsToken 就走，不空等 sdkToken
        boolean needWg = in.optBoolean("needWg", true);
        String body = PREPARE_JS
                + "const needWg = " + (needWg ? "true" : "false") + ";\n"
                + "async function readIdentity(timeout) {\n"
                + "  if (typeof getJsToken === 'function') {\n"
                + "    const got = await new Promise((resolve) => {\n"
                + "      const timer = setTimeout(() => { resolve(null); }, timeout + 1200);\n"
                + "      try {\n"
                + "        getJsToken(function (res) {\n"
                + "          clearTimeout(timer);\n"
                + "          resolve(res || {});\n"
                + "        }, timeout);\n"
                + "      } catch (err) { clearTimeout(timer); resolve(null); }\n"
                + "    });\n"
                + "    if (got) return { jsToken: String(got.jsToken || ''), sdkToken: String(got.sdkToken || got.sdk_token || got.wgSdkToken || '') };\n"
                + "  }\n"
                + "  try {\n"
                + "    if (window.babelSecurity) {\n"
                + "      const bs = await Promise.resolve(window.babelSecurity);\n"
                + "      if (bs && bs.resolveGiaAndFinger) {\n"
                + "        const fn = bs.resolveGiaAndFinger;\n"
                + "        const o = (typeof fn === 'function') ? await fn.call(bs) : await fn;\n"
                + "        if (o) return { jsToken: String(o.jsToken || ''), sdkToken: String(o.sdkToken || o.sdk_token || '') };\n"
                + "      }\n"
                + "    }\n"
                + "  } catch (err) {}\n"
                + "  return null;\n"
                + "}\n"
                + "const deadline = Date.now() + (needWg ? 8000 : 5000);\n"
                + "let latest = { jsToken: '', sdkToken: '' };\n"
                + "let firstJsAt = 0;\n"
                + "let note = '';\n"
                + "while (Date.now() < deadline) {\n"
                + "  const pair = await readIdentity(needWg ? 2500 : 50);\n"
                + "  if (pair) {\n"
                + "    if (pair.jsToken) { latest.jsToken = pair.jsToken; if (!firstJsAt) firstJsAt = Date.now(); }\n"
                + "    if (pair.sdkToken) latest.sdkToken = pair.sdkToken;\n"
                + "    if (latest.jsToken && latest.sdkToken) return latest;\n"
                + "    if (latest.jsToken && (!needWg || (firstJsAt && Date.now() - firstJsAt > 2500))) return latest;\n"
                + "  }\n"
                + "  note = (typeof getJsToken !== 'function') ? 'getJsToken 不存在' : '未拿到 sdkToken';\n"
                + "  await new Promise((r) => setTimeout(r, needWg ? 300 : 120));\n"
                + "}\n"
                + "if (latest.jsToken || latest.sdkToken) return latest;\n"
                + "return note ? ('__empty__' + note) : '';\n";
        JSONObject res = evalRaw(body, 40000);
        Object payload = res.opt("value");
        String token = "";
        String wg = "";
        if (payload instanceof JSONObject) {
            token = ((JSONObject) payload).optString("jsToken", "");
            wg = ((JSONObject) payload).optString("sdkToken", "");
        } else {
            String text = String.valueOf(payload);
            if (text.startsWith("__empty__")) {
                String note = text.replace("__empty__", "");
                throw new Exception(note.isEmpty() ? "没有拿到设备令牌" : ("没有拿到设备令牌: " + note));
            }
            if (text != null && !text.isEmpty() && !"null".equals(text)) token = text;
        }
        if (token.isEmpty() && wg.isEmpty()) {
            throw new Exception("没有拿到设备令牌");
        }
        String screen = "440*900";
        try {
            String value = evalString("(() => { const width = (document.body && document.body.clientWidth) || window.innerWidth || 440; "
                    + "const height = (document.body && document.body.clientHeight) || window.innerHeight || 900; "
                    + "return Math.round(width) + '*' + Math.round(height); })()", 5000);
            if (value != null && value.contains("*") && !value.startsWith("0")) screen = value;
        } catch (Throwable ignored) {}
        JSONObject out = new JSONObject();
        out.put("eid", token);
        out.put("wg", wg);
        out.put("screen", screen);
        return out;
    }

    private static JSONObject opAar(JSONObject in) throws Exception {
        ensurePage();
        Object payload = in.opt("payload");
        String payloadJson = payload == null || payload == JSONObject.NULL
                ? "{}" : String.valueOf(payload);
        String body = "const payload = " + payloadJson + ";\n"
                + "if (typeof AAR2 !== 'function') {\n"
                + "  await new Promise((resolve, reject) => {\n"
                + "    const s = document.createElement('script');\n"
                + "    s.src = 'https://jrsecstatic.jdpay.com/jr-sec-dev-static/aar2-2.1.0.min.js';\n"
                + "    s.onload = () => resolve();\n"
                + "    s.onerror = () => reject(new Error('金融签名脚本加载失败'));\n"
                + "    (document.head || document.documentElement).appendChild(s);\n"
                + "  });\n"
                + "}\n"
                + "const signer = new AAR2();\n"
                + "const nonce = signer.nonce();\n"
                + "const text = JSON.stringify(payload);\n"
                + "const signature = signer.sign(text, nonce);\n"
                + "if (!signature) throw new Error('金融签名是空的');\n"
                + "return { nonce: String(nonce), signData: text, signature: String(signature) };\n";
        JSONObject res = evalRaw(body, 20000);
        Object value = res.opt("value");
        if (!(value instanceof JSONObject)) throw new Exception("empty");
        return (JSONObject) value;
    }

    private static void setJdCookies(String text) {
        String raw = text == null ? "" : text.trim();
        if (raw.isEmpty()) return;
        CookieManager cm = CookieManager.getInstance();
        for (String url : COOKIE_URLS) {
            for (String part : raw.split(";")) {
                String item = part.trim();
                int eq = item.indexOf('=');
                if (eq <= 0) continue;
                String name = item.substring(0, eq).trim();
                String value = item.substring(eq + 1).trim();
                if (name.isEmpty() || name.contains(" ") || value.contains("\n")) continue;
                try {
                    cm.setCookie(url, name + "=" + value + "; path=/; secure");
                } catch (Throwable ignored) {}
            }
        }
        try { cm.flush(); } catch (Throwable ignored) {}
    }

    private static JSONObject opFetch(JSONObject in) throws Exception {
        ensurePage();
        setJdCookies(str(in, "cookie"));
        JSONObject arg = new JSONObject();
        arg.put("url", str(in, "url"));
        arg.put("cookie", str(in, "cookie"));
        Object form = in.opt("form");
        arg.put("form", form == null || form == JSONObject.NULL ? new JSONObject() : form);
        arg.put("method", "GET".equalsIgnoreCase(str(in, "method")) ? "GET" : "POST");
        arg.put("raw", in.has("raw") && in.opt("raw") instanceof String ? in.opt("raw") : "");
        String body = "const input = " + arg + ";\n"
                + "for (const part of String(input.cookie || '').split(';')) {\n"
                + "  const item = part.trim();\n"
                + "  if (!item || item.indexOf('=') < 0) continue;\n"
                + "  try { document.cookie = item + '; path=/; domain=.jd.com; Secure'; } catch (e) {}\n"
                + "}\n"
                + "if (typeof window.__farmNativeFetch !== 'function') {\n"
                + "  const frame = document.createElement('iframe');\n"
                + "  frame.setAttribute('style', 'display:none');\n"
                + "  (document.documentElement || document.body).appendChild(frame);\n"
                + "  window.__farmNativeFetch = frame.contentWindow.fetch.bind(frame.contentWindow);\n"
                + "}\n"
                + "const method = input.method === 'GET' ? 'GET' : 'POST';\n"
                + "const params = new URLSearchParams(input.form || {});\n"
                + "const url = method === 'GET'\n"
                + "  ? input.url + (String(input.url).indexOf('?') >= 0 ? '&' : '?') + params.toString()\n"
                + "  : input.url;\n"
                + "const init = { method, credentials: 'include', headers: { 'Accept': 'application/json, text/plain, */*' } };\n"
                + "if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {\n"
                + "  init.signal = AbortSignal.timeout(20000);\n"
                + "}\n"
                + "if (url.indexOf('https://api.m.jd.com/') === 0) {\n"
                + "  init.headers['request-from'] = 'native';\n"
                + "}\n"
                + "if (method === 'POST' && input.raw) {\n"
                + "  init.headers['Content-Type'] = 'text/plain;charset=UTF-8';\n"
                + "  init.body = input.raw;\n"
                + "} else if (method === 'POST') {\n"
                + "  init.headers['Content-Type'] = 'application/x-www-form-urlencoded';\n"
                + "  init.body = params;\n"
                + "}\n"
                + "let resp;\n"
                + "try { resp = await window.__farmNativeFetch(url, init); }\n"
                + "catch (err) { throw new Error('页面请求失败: ' + (err && err.message ? err.message : err)); }\n"
                + "let text = '';\n"
                + "try { text = await resp.text(); } catch (e) {}\n"
                + "let wl = null;\n"
                + "try { wl = resp.headers.get('x-api-wl-message'); } catch (e) {}\n"
                + "return { status: resp.status, wl: wl, text: text };\n";
        JSONObject res = evalRaw(body, 35000);
        Object value = res.opt("value");
        if (!(value instanceof JSONObject)) throw new Exception("empty");
        return (JSONObject) value;
    }

    private static boolean isJdMallPage(String href) {
        String text = String.valueOf(href == null ? "" : href);
        return text.startsWith("https://pro.m.jd.com/")
                || text.startsWith("https://pages.jd.com/")
                || text.startsWith("https://h5static.m.jd.com/")
                || text.startsWith("https://lps.jd.com/")
                || text.startsWith("http://lps.jd.com/")
                || text.startsWith("https://item.jd.com/")
                || text.startsWith("http://item.jd.com/")
                || text.startsWith("https://item.m.jd.com/")
                || text.startsWith("http://item.m.jd.com/")
                || text.startsWith("https://comment.m.jd.com/")
                || text.startsWith("http://comment.m.jd.com/")
                || text.startsWith("https://home.m.jd.com/");
    }

    private static boolean isJrPage(String url) {
        try {
            android.net.Uri u = android.net.Uri.parse(String.valueOf(url == null ? "" : url));
            String scheme = u.getScheme();
            String host = u.getHost();
            if (!"https".equalsIgnoreCase(scheme) || host == null) return false;
            return host.equals("jr.jd.com") || host.endsWith(".jr.jd.com");
        } catch (Throwable t) {
            return false;
        }
    }

    private static JSONObject opGoto(JSONObject in) throws Exception {
        String url = str(in, "url");
        if (!isJdMallPage(url)) throw new Exception("页面地址不正确");
        String marker = str(in, "marker");
        loadUrl(url);
        String href = "";
        for (int i = 0; i < 35; i++) {
            sleep(400);
            try {
                Object v = evalValue("String(location.href || '')", 5000);
                href = v == null || v == JSONObject.NULL ? "" : String.valueOf(v);
            } catch (Throwable t) {
                href = "";
            }
            if (isJdMallPage(href) && (marker.isEmpty() || href.contains(marker))) break;
        }
        if (!isJdMallPage(href) || (!marker.isEmpty() && !href.contains(marker))) {
            throw new Exception("页面没有打开: " + (href.length() > 180 ? href.substring(0, 180) : href));
        }
        JSONObject out = new JSONObject();
        out.put("href", href);
        return out;
    }

    private static JSONObject opPage(JSONObject in) throws Exception {
        JSONObject info = new JSONObject();
        info.put("href", "");
        info.put("title", "");
        info.put("actId", "");
        for (int i = 0; i < 8; i++) {
            try {
                JSONObject res = evalRaw("return (() => {\n"
                        + "  const href = location.href || '';\n"
                        + "  const matched = href.match(/\\/active\\/([A-Za-z0-9]+)\\/index\\.html/);\n"
                        + "  return { href, title: document.title || '', actId: window.jdUnionGetCouponlayer_actId || (matched ? matched[1] : '') };\n"
                        + "})();", 8000);
                Object value = res.opt("value");
                if (value instanceof JSONObject) info = (JSONObject) value;
            } catch (Throwable ignored) {}
            String title = info.optString("title", "");
            if (!title.isEmpty() && !"挑好物逛京东".equals(title)) break;
            sleep(500);
        }
        return info;
    }

    private static JSONObject opOpen(JSONObject in) throws Exception {
        String url = str(in, "url");
        if (!isJrPage(url)) throw new Exception("页面地址不正确");
        loadUrl(url);
        long wait = Math.min(Math.max(in.optLong("wait", 2000), 500), 8000);
        sleep(wait);
        String href = "";
        try {
            Object v = evalValue("String(location.href || '')", 5000);
            href = v == null || v == JSONObject.NULL ? "" : String.valueOf(v);
        } catch (Throwable ignored) {}
        JSONObject out = new JSONObject();
        out.put("href", href);
        return out;
    }

    private static void clearNet() {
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

    private static JSONObject opEval(JSONObject in) throws Exception {
        ensurePage();
        String source = str(in, "source");
        if (source.isEmpty()) source = "null";
        Object value = evalValue(source, 30000);
        JSONObject out = new JSONObject();
        out.put("value", value == null ? JSONObject.NULL : value);
        return out;
    }

    // ------------------------------------------------------------------ document-start hook

    private static final String HOOK_JS =
            "(function(){try{\n"
            + "  if (window.__jdNetHook) return; window.__jdNetHook = true;\n"
            + "  if (!window.__jdNet) window.__jdNet = [];\n"
            + "  if (typeof window.fetch === 'function' && !window.__farmNativeFetch) {\n"
            + "    try { window.__farmNativeFetch = window.fetch.bind(window); } catch (e) {}\n"
            + "  }\n"
            + "  var LIMIT = 80, TEXT_MAX = 60000, REQ_MAX = 8000, TOTAL_MAX = 1500000;\n"
            + "  var seq = 0;\n"
            + "  function abs(u) { try { return new URL(String(u), location.href).href; } catch (e) { return String(u || ''); } }\n"
            + "  function bucket() {\n"
            + "    try { if (window.top && window.top !== window) { if (!window.top.__jdNet) window.top.__jdNet = []; return window.top.__jdNet; } } catch (e) {}\n"
            + "    if (!window.__jdNet) window.__jdNet = [];\n"
            + "    return window.__jdNet;\n"
            + "  }\n"
            + "  function clip(s, n) { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) : s; }\n"
            + "  function isStatic(u) {\n"
            + "    try {\n"
            + "      var raw = String(u || '');\n"
            + "      if (raw.indexOf('blob:') === 0 || raw.indexOf('data:') === 0) return true;\n"
            + "      var path = raw.split('#')[0].split('?')[0].toLowerCase();\n"
            + "      if (/\\.(js|mjs|css|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|eot|otf|mp4|mp3|m4a|webm|m3u8|map|wasm)$/.test(path)) return true;\n"
            + "      return false;\n"
            + "    } catch (e) { return false; }\n"
            + "  }\n"
            + "  function toText(b) {\n"
            + "    try {\n"
            + "      if (b == null) return '';\n"
            + "      if (typeof b === 'string') return b;\n"
            + "      if (typeof URLSearchParams !== 'undefined' && b instanceof URLSearchParams) return b.toString();\n"
            + "      if (typeof FormData !== 'undefined' && b instanceof FormData) {\n"
            + "        var parts = [];\n"
            + "        b.forEach(function(v, k) { parts.push(k + '=' + (typeof v === 'string' ? v : '[file]')); });\n"
            + "        return parts.join('&');\n"
            + "      }\n"
            + "      if (typeof b === 'object') { try { return JSON.stringify(b); } catch (e) {} }\n"
            + "      return String(b);\n"
            + "    } catch (e) { return ''; }\n"
            + "  }\n"
            + "  function push(rec) {\n"
            + "    try {\n"
            + "      rec.seq = ++seq;\n"
            + "      try {\n"
            + "        var arr = bucket();\n"
            + "        arr.push(rec);\n"
            + "        while (arr.length > LIMIT) arr.shift();\n"
            + "        var total = 0;\n"
            + "        for (var i = 0; i < arr.length; i++) total += String(arr[i].text || '').length + String(arr[i].req || '').length;\n"
            + "        while (total > TOTAL_MAX && arr.length > 1) {\n"
            + "          var gone = arr.shift();\n"
            + "          total -= String(gone.text || '').length + String(gone.req || '').length;\n"
            + "        }\n"
            + "      } catch (e) {}\n"
            + "      try { if (window.__jdEngine && window.__jdEngine.net) window.__jdEngine.net(JSON.stringify(rec)); } catch (e) {}\n"
            + "    } catch (e) {}\n"
            + "  }\n"
            + "  function mkRec(url, method, body, t0) {\n"
            + "    return { url: abs(url), method: String(method || 'GET').toUpperCase(), status: 0, req: clip(toText(body), REQ_MAX), text: '', ct: '', wl: '', t: t0 || Date.now(), dur: 0 };\n"
            + "  }\n"
            + "  function finish(rec, status, text, ct, wl) {\n"
            + "    try {\n"
            + "      if (isStatic(rec.url)) return;\n"
            + "      if (/^(image|audio|video|font)\\//i.test(String(ct || ''))) return;\n"
            + "      rec.status = status || 0;\n"
            + "      rec.text = clip(text, TEXT_MAX);\n"
            + "      rec.ct = clip(ct, 80);\n"
            + "      rec.wl = clip(wl, 400);\n"
            + "      rec.dur = Math.max(0, Date.now() - rec.t);\n"
            + "      push(rec);\n"
            + "    } catch (e) {}\n"
            + "  }\n"
            + "  if (typeof window.fetch === 'function') {\n"
            + "    var origFetch = window.fetch;\n"
            + "    window.fetch = function(input, init) {\n"
            + "      var url = '', method = 'GET', body = null;\n"
            + "      try { url = typeof input === 'string' ? input : (input && input.url) || String(input); } catch (e) {}\n"
            + "      try { method = (init && init.method) || (input && input.method) || 'GET'; } catch (e) {}\n"
            + "      try { if (init && init.body != null) body = init.body; } catch (e) {}\n"
            + "      var rec = mkRec(url, method, body, Date.now());\n"
            + "      var p = origFetch.apply(this, arguments);\n"
            + "      try {\n"
            + "        p.then(function(resp) {\n"
            + "          try {\n"
            + "            var ct = '', wl = '';\n"
            + "            try { ct = resp.headers.get('content-type') || ''; } catch (e) {}\n"
            + "            try { wl = resp.headers.get('x-api-wl-message') || ''; } catch (e) {}\n"
            + "            resp.clone().text().then(function(text) { finish(rec, resp.status, text, ct, wl); })\n"
            + "              .catch(function() { finish(rec, resp.status, '', ct, wl); });\n"
            + "          } catch (e) {}\n"
            + "        }).catch(function() {});\n"
            + "      } catch (e) {}\n"
            + "      return p;\n"
            + "    };\n"
            + "  }\n"
            + "  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {\n"
            + "    var xOpen = window.XMLHttpRequest.prototype.open;\n"
            + "    var xSend = window.XMLHttpRequest.prototype.send;\n"
            + "    var xSetHdr = window.XMLHttpRequest.prototype.setRequestHeader;\n"
            + "    window.XMLHttpRequest.prototype.open = function(method, url) {\n"
            + "      try { this.__jdRec = mkRec(url, method, null, Date.now()); } catch (e) {}\n"
            + "      return xOpen.apply(this, arguments);\n"
            + "    };\n"
            + "    if (xSetHdr) {\n"
            + "      window.XMLHttpRequest.prototype.setRequestHeader = function(k, v) {\n"
            + "        try {\n"
            + "          if (this.__jdRec && this.__jdRec.ct === '') {\n"
            + "            var key = String(k || '').toLowerCase();\n"
            + "            if (key === 'content-type') this.__jdRec.ct = String(v || '');\n"
            + "          }\n"
            + "        } catch (e) {}\n"
            + "        return xSetHdr.apply(this, arguments);\n"
            + "      };\n"
            + "    }\n"
            + "    window.XMLHttpRequest.prototype.send = function(body) {\n"
            + "      var xhr = this;\n"
            + "      try {\n"
            + "        if (xhr.__jdRec) {\n"
            + "          xhr.__jdRec.req = clip(toText(body), REQ_MAX);\n"
            + "          xhr.__jdRec.t = Date.now();\n"
            + "        }\n"
            + "      } catch (e) {}\n"
            + "      try {\n"
            + "        xhr.addEventListener('loadend', function() {\n"
            + "          try {\n"
            + "            var rec = xhr.__jdRec;\n"
            + "            if (!rec || !rec.url) return;\n"
            + "            var text = '';\n"
            + "            try {\n"
            + "              if (!xhr.responseType || xhr.responseType === 'text') text = xhr.responseText;\n"
            + "              else if (xhr.responseType === 'json') text = JSON.stringify(xhr.response);\n"
            + "            } catch (e) {}\n"
            + "            var ct = '', wl = '';\n"
            + "            try { ct = xhr.getResponseHeader('content-type') || ''; } catch (e) {}\n"
            + "            try { wl = xhr.getResponseHeader('x-api-wl-message') || ''; } catch (e) {}\n"
            + "            finish(rec, xhr.status, text, ct || rec.ct, wl);\n"
            + "          } catch (e) {}\n"
            + "        });\n"
            + "      } catch (e) {}\n"
            + "      return xSend.apply(this, arguments);\n"
            + "    };\n"
            + "  }\n"
            + "  try {\n"
            + "    if (navigator && typeof navigator.sendBeacon === 'function') {\n"
            + "      var beacon = navigator.sendBeacon.bind(navigator);\n"
            + "      navigator.sendBeacon = function(url, data) {\n"
            + "        var ok = false;\n"
            + "        try { ok = beacon.apply(navigator, arguments); } catch (e) {}\n"
            + "        try { finish(mkRec(url, 'POST', data, Date.now()), 0, '', 'beacon', ''); } catch (e) {}\n"
            + "        return ok;\n"
            + "      };\n"
            + "    }\n"
            + "  } catch (e) {}\n"
            + "  function sweep() {\n"
            + "    try {\n"
            + "      var els = document.querySelectorAll('audio,video');\n"
            + "      for (var i = 0; i < els.length; i++) {\n"
            + "        try {\n"
            + "          var el = els[i];\n"
            + "          if (!el.muted) el.muted = true;\n"
            + "          try { el.defaultMuted = true; } catch (e1) {}\n"
            + "          try { el.autoplay = false; } catch (e1) {}\n"
            + "          if (!el.paused) el.pause();\n"
            + "        } catch (e1) {}\n"
            + "      }\n"
            + "    } catch (e) {}\n"
            + "  }\n"
            + "  function stopMedia(ev) {\n"
            + "    try {\n"
            + "      var t = ev && ev.target;\n"
            + "      if (t && t.tagName && (t.tagName === 'AUDIO' || t.tagName === 'VIDEO')) {\n"
            + "        t.muted = true;\n"
            + "        try { t.pause(); } catch (e) {}\n"
            + "      }\n"
            + "    } catch (e) {}\n"
            + "  }\n"
            + "  window.__jdMuteSweep = sweep;\n"
            + "  try {\n"
            + "    if (window.HTMLMediaElement && window.HTMLMediaElement.prototype) {\n"
            + "      window.HTMLMediaElement.prototype.play = function() {\n"
            + "        try { this.muted = true; this.pause(); } catch (e) {}\n"
            + "        return Promise.resolve();\n"
            + "      };\n"
            + "    }\n"
            + "  } catch (e) {}\n"
            + "  try {\n"
            + "    if (typeof window.Audio === 'function') {\n"
            + "      var OrigAudio = window.Audio;\n"
            + "      window.Audio = function(src) {\n"
            + "        var a = new OrigAudio(src);\n"
            + "        try { a.muted = true; a.autoplay = false; a.setAttribute('preload', 'none'); } catch (e) {}\n"
            + "        return a;\n"
            + "      };\n"
            + "    }\n"
            + "  } catch (e) {}\n"
            + "  try {\n"
            + "    var wrapAC = function(AC) {\n"
            + "      if (typeof AC !== 'function') return AC;\n"
            + "      var Wrapped = function() {\n"
            + "        var ctx = new (Function.prototype.bind.apply(AC, [null].concat(Array.prototype.slice.call(arguments))))();\n"
            + "        try { if (ctx && typeof ctx.suspend === 'function') ctx.suspend(); } catch (e) {}\n"
            + "        return ctx;\n"
            + "      };\n"
            + "      Wrapped.prototype = AC.prototype;\n"
            + "      try {\n"
            + "        AC.prototype.resume = function() {\n"
            + "          try { this.suspend(); } catch (e) {}\n"
            + "          return Promise.resolve();\n"
            + "        };\n"
            + "      } catch (e) {}\n"
            + "      return Wrapped;\n"
            + "    };\n"
            + "    if (window.AudioContext) window.AudioContext = wrapAC(window.AudioContext);\n"
            + "    if (window.webkitAudioContext) window.webkitAudioContext = wrapAC(window.webkitAudioContext);\n"
            + "  } catch (e) {}\n"
            + "  try {\n"
            + "    document.addEventListener('play', stopMedia, true);\n"
            + "    document.addEventListener('playing', stopMedia, true);\n"
            + "  } catch (e) {}\n"
            + "  try { document.addEventListener('DOMContentLoaded', sweep, true); } catch (e) {}\n"
            + "  try { window.addEventListener('load', sweep, true); } catch (e) {}\n"
            + "}catch(e){}})();\n"
            + "\n";

    private static final String MUTE_JS =
            "(function(){try{\n"
            + "  if (window.__jdMuteSweep) window.__jdMuteSweep();\n"
            + "  if (window.top && window.top !== window) { try { if (window.top.__jdMuteSweep) window.top.__jdMuteSweep(); } catch (e) {} }\n"
            + "}catch(e){}})();\n"
            + "\n";
}
