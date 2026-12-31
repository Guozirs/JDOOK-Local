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

    private static JSONObject findNet(String match, boolean firstOnly, long sinceMs) throws Exception {
        Object v = evalValue("JSON.stringify(window.__jdNet || [])", 8000);
        JSONArray rows;
        try {
            rows = new JSONArray(v == null || v == JSONObject.NULL ? "[]" : String.valueOf(v));
        } catch (Throwable t) {
            rows = new JSONArray();
        }
        JSONObject found = null;
        for (int i = 0; i < rows.length(); i++) {
            JSONObject rec = rows.optJSONObject(i);
            if (rec == null) continue;
            if (rec.optLong("t", 0) < sinceMs) continue;
            String m = rec.optString("method", "GET").toUpperCase();
            String url = rec.optString("url", "");
            String text = rec.optString("text", "");
            if (firstOnly) {
                if (!"POST".equals(m)) continue;
                if (!url.contains(match)) continue;
                if (text.isEmpty()) continue;
                if (found == null) found = rec;
            } else {
                if (rec.optLong("t", 0) >= sinceMs) {
                    // sniff mode handled separately
                }
            }
        }
        return found;
    }

    private static void clearNet() {
        try {
            evalValue("(() => { window.__jdNet = []; try { if (window.top && window.top !== window && window.top.__jdNet) window.top.__jdNet = []; } catch (e) {} return true; })()", 4000);
        } catch (Throwable ignored) {}
    }

    private static JSONObject opListen(JSONObject in) throws Exception {
        String pageUrl = str(in, "url");
        String match = str(in, "match");
        if (!isJrPage(pageUrl)) throw new Exception("页面地址不正确");
        if (!match.matches("[\\w./-]{8,80}")) throw new Exception("没有指定接口");
        setJdCookies(str(in, "cookie"));
        clearNet();
        long since = System.currentTimeMillis() - 500;
        loadUrl(pageUrl);
        long waitMs = Math.min(Math.max(in.optLong("wait", 10000), 2000), 15000);
        long deadline = System.currentTimeMillis() + waitMs;
        while (System.currentTimeMillis() < deadline) {
            sleep(300);
            try {
                JSONObject rec = findNet(match, true, since);
                if (rec != null) {
                    JSONObject out = new JSONObject();
                    out.put("status", rec.optInt("status", 0));
                    out.put("text", rec.optString("text", ""));
                    return out;
                }
            } catch (Throwable ignored) {}
        }
        throw new Exception("没有等到领取接口");
    }

    private static JSONObject opSniff(JSONObject in) throws Exception {
        String url = str(in, "url");
        if (!url.isEmpty()) {
            if (!isJdMallPage(url)) throw new Exception("页面地址不正确");
            clearNet();
            setJdCookies(str(in, "cookie"));
            loadUrl(url);
            long wait = Math.min(Math.max(in.optLong("wait", 5000), 1000), 15000);
            sleep(wait);
        }
        Object v = evalValue("JSON.stringify((window.__jdNet || []).map(r => ({ url: r.url, post: '', body: String(r.text || '').slice(0, 80000) })))", 8000);
        JSONArray rows;
        try {
            rows = new JSONArray(v == null || v == JSONObject.NULL ? "[]" : String.valueOf(v));
        } catch (Throwable t) {
            rows = new JSONArray();
        }
        // keep at most 40 newest entries like the original engine
        if (rows.length() > 40) {
            JSONArray cut = new JSONArray();
            for (int i = rows.length() - 40; i < rows.length(); i++) cut.put(rows.opt(i));
            rows = cut;
        }
        JSONObject out = new JSONObject();
        out.put("rows", rows);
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
            + "  function abs(u) { try { return new URL(String(u), location.href).href; } catch (e) { return String(u || ''); } }\n"
            + "  function bucket() {\n"
            + "    try { if (window.top && window.top !== window) { if (!window.top.__jdNet) window.top.__jdNet = []; return window.top.__jdNet; } } catch (e) {}\n"
            + "    if (!window.__jdNet) window.__jdNet = [];\n"
            + "    return window.__jdNet;\n"
            + "  }\n"
            + "  function push(rec) {\n"
            + "    try { var arr = bucket(); arr.push(rec); while (arr.length > 40) arr.shift(); } catch (e) {}\n"
            + "  }\n"
            + "  if (typeof window.fetch === 'function') {\n"
            + "    var origFetch = window.fetch;\n"
            + "    window.fetch = function(input, init) {\n"
            + "      var url = ''; var method = 'GET';\n"
            + "      try { url = typeof input === 'string' ? input : (input && input.url) || String(input); } catch (e) {}\n"
            + "      try { method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase(); } catch (e) {}\n"
            + "      var p = origFetch.apply(this, arguments);\n"
            + "      try {\n"
            + "        p.then(function(resp) {\n"
            + "          try {\n"
            + "            var rec = { url: abs(url), method: method, status: resp.status, text: '', t: Date.now() };\n"
            + "            resp.clone().text().then(function(text) { rec.text = String(text || '').slice(0, 200000); push(rec); })\n"
            + "              .catch(function() { push(rec); });\n"
            + "          } catch (e) {}\n"
            + "        }).catch(function() {});\n"
            + "      } catch (e) {}\n"
            + "      return p;\n"
            + "    };\n"
            + "  }\n"
            + "  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {\n"
            + "    var open = window.XMLHttpRequest.prototype.open;\n"
            + "    var send = window.XMLHttpRequest.prototype.send;\n"
            + "    window.XMLHttpRequest.prototype.open = function(method, url) {\n"
            + "      try { this.__jdRec = { url: abs(url), method: String(method || 'GET').toUpperCase(), status: 0, text: '', t: 0 }; } catch (e) {}\n"
            + "      return open.apply(this, arguments);\n"
            + "    };\n"
            + "    window.XMLHttpRequest.prototype.send = function() {\n"
            + "      var xhr = this;\n"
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
            + "            rec.status = xhr.status; rec.text = String(text || '').slice(0, 200000); rec.t = Date.now();\n"
            + "            if (rec.url.indexOf('blob:') !== 0 && rec.url.indexOf('data:') !== 0) push(rec);\n"
            + "          } catch (e) {}\n"
            + "        });\n"
            + "      } catch (e) {}\n"
            + "      return send.apply(this, arguments);\n"
            + "    };\n"
            + "  }\n"
            + "}catch(e){}})();\n";
}
