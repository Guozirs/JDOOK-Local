package com.jdook.local.xposed;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;

import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import io.github.libxposed.api.XposedInterface;
import io.github.libxposed.api.XposedModule;
import io.github.libxposed.api.XposedModuleInterface;

/**
 * libxposed API 102 module (LSPosed / Vector).
 *
 * Loaded into the JD app process. Whenever the host app resumes an activity (or syncs a cookie
 * into WebView) this reads the host's own pt_key / pt_pin cookie and hands it to the JDOOK app
 * via an explicit broadcast, so JDOOK works with the existing JD login with zero setup.
 *
 * Whether syncing is allowed is controlled by the JDOOK app through RemotePreferences
 * (group "jdook_cfg", key "auto_sync"); hooked processes can only read them.
 */
public class JdookModule extends XposedModule {
    private static final String TAG = "[JDOOK] ";
    private static final String TARGET_PKG = "com.jingdong.app.mall";
    private static final String RECEIVER_PKG = "com.jdook.local";
    private static final String RECEIVER_CLS = "com.jdook.local.CookieReceiver";
    private static final String ACTION = "com.jdook.local.action.IMPORT_COOKIE";
    private static final String CFG_GROUP = "jdook_cfg";
    private static final String KEY_AUTO_SYNC = "auto_sync";

    private static final String[] COOKIE_URLS = {
            "https://home.m.jd.com/", "https://www.jd.com/", "https://m.jd.com/",
            "https://plogin.m.jd.com/", "https://passport.jd.com/", "https://api.m.jd.com/"
    };
    private static final Pattern PT_KEY = Pattern.compile("(?:^|;\\s*)pt_key=([^;]+)");
    private static final Pattern PT_PIN = Pattern.compile("(?:^|;\\s*)pt_pin=([^;]+)");
    /** wg-sdk-token: jdd01 prefix, 100+ chars. Same family as x-api-eid-token. */
    private static final Pattern WG_TOKEN = Pattern.compile("jdd01[A-Za-z0-9_\\-+/=%]{80,600}");
    /** tttparams travels as a base64 blob on api.m.jd.com queries / Referer headers. */
    private static final Pattern TTT_PARAM = Pattern.compile("tttparams=([^&#\\s\"'<>]{24,})");
    private static final Pattern AREA_VALUE = Pattern.compile("\\d{1,4}(?:_\\d{1,7}){2,3}");
    private static final Pattern COORD_VALUE = Pattern.compile("-?\\d{1,3}\\.\\d+");

    private volatile Context appContext;
    private volatile Handler main;
    private volatile String lastSynced = "";
    private volatile String lastWg = "";
    private volatile String lastTtt = "";
    private volatile String lastTttSig = "";
    private volatile String lastArea = "";
    private volatile String lastLng = "";
    private volatile String lastLat = "";
    private volatile long lastLocReadAt = 0L;
    private volatile long lastLocAcceptedAt = 0L;
    private volatile boolean haveStrongLoc = false;
    private volatile boolean sampleLogged = false;
    private volatile long lastCheckAt = 0L;
    private volatile boolean cookieHookTried = false;
    private volatile ClassLoader hostLoader;
    private volatile boolean wgFetchRunning = false;
    private volatile long lastWgFetchAt = 0L;
    private volatile int retryBudget = 0;
    private volatile boolean retryPosted = false;
    private final java.util.concurrent.atomic.AtomicBoolean delivering =
            new java.util.concurrent.atomic.AtomicBoolean(false);
    private boolean installed = false;

    @Override
    public void onModuleLoaded(XposedModuleInterface.ModuleLoadedParam param) {
        try {
            log(4, null, TAG + "loaded process=" + param.getProcessName()
                    + " framework=" + getFrameworkName() + " " + getFrameworkVersion()
                    + " api=" + getApiVersion());
        } catch (Throwable ignored) {}
    }

    @Override
    public void onPackageReady(XposedModuleInterface.PackageReadyParam param) {
        String pkg = param.getPackageName();
        if (!TARGET_PKG.equals(pkg)) return;
        if (installed) return;
        installed = true;
        try {
            hostLoader = param.getClassLoader();
        } catch (Throwable ignored) {}
        try {
            main = new Handler(Looper.getMainLooper());

            // 1) Grab the Application context as early as possible (SDK method, no hidden API).
            try {
                Class<?> cw = Class.forName("android.content.ContextWrapper");
                Method attach = cw.getDeclaredMethod("attachBaseContext", Context.class);
                hook(attach).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        Object r = chain.proceed();
                        try {
                            Object self = chain.getThisObject();
                            if (self instanceof android.app.Application) {
                                Object arg = chain.getArg(0);
                                Context c = (arg instanceof Context) ? (Context) arg : (Context) self;
                                appContext = c.getApplicationContext() != null ? c.getApplicationContext() : c;
                            }
                        } catch (Throwable ignored) {}
                        return r;
                    }
                });
                log(4, null, TAG + "hooked ContextWrapper.attachBaseContext in " + pkg);
            } catch (Throwable t) {
                log(5, null, TAG + "attachBaseContext hook skipped: " + t);
            }

            // 2) Primary trigger: Activity.onResume (SDK method, catches every activity).
            try {
                Class<?> act = Class.forName("android.app.Activity");
                Method onResume = act.getDeclaredMethod("onResume");
                hook(onResume).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            Object self = chain.getThisObject();
                            if (self instanceof Activity) onActivityResumed((Activity) self);
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked Activity.onResume in " + pkg);
            } catch (Throwable t) {
                log(5, null, TAG + "Activity.onResume hook skipped: " + t);
            }

            // 3) Fallback trigger: Instrumentation.callActivityOnResume (covers activities that
            //    override onResume without calling super). Hidden API, so best effort only.
            try {
                Class<?> instr = Class.forName("android.app.Instrumentation");
                Method resume = instr.getDeclaredMethod("callActivityOnResume", Activity.class);
                hook(resume).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            Object arg = chain.getArg(0);
                            if (arg instanceof Activity) onActivityResumed((Activity) arg);
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked Instrumentation.callActivityOnResume in " + pkg);
            } catch (Throwable t) {
                log(5, null, TAG + "Instrumentation hook skipped: " + t);
            }
        } catch (Throwable t) {
            log(6, null, TAG + "hook failed in " + pkg, t);
        }
        try {
            installTokenHooks();
        } catch (Throwable t) {
            log(5, null, TAG + "token hooks failed: " + t);
        }
        try {
            installBiometricHooks();
        } catch (Throwable t) {
            log(5, null, TAG + "biometric hook failed: " + t);
        }
    }

    // ----------------------------------------------------------------- wg-sdk-token capture
    //
    // wg-sdk-token is minted inside the JD app (native SDK) and travels in plain text on
    // requests to api.m.jd.com: as a form field "wg-sdk-token" (also sent as "xReqSdkToken"
    // from H5 page requests). It cannot be forged outside the app, so we sniff it off the
    // JD app's own traffic and hand it to JDOOK the same way we hand over the cookie.

    private Class<?> loadHostClass(String name) throws ClassNotFoundException {
        ClassLoader cl = hostLoader;
        if (cl != null) {
            try {
                return Class.forName(name, false, cl);
            } catch (Throwable ignored) {}
        }
        return Class.forName(name);
    }

    private static boolean isWgKey(String name) {
        if (name == null) return false;
        String n = name.trim();
        return n.equalsIgnoreCase("wg-sdk-token") || n.equalsIgnoreCase("xReqSdkToken")
                || n.equalsIgnoreCase("wg-sdk-token".replace("-", "_")) || n.equalsIgnoreCase("wgSdkToken");
    }

    private void installTokenHooks() {
        hookOkHttp();
        hookWebView();
        hookUriBuilder();
        hookGenericSinks();
    }

    /**
     * True source of wg-sdk-token: JD's own JR risk SDK. BiometricManager.getCacheTokenByBizId()
     * mints/returns the "jdd01..." token that H5 hands out as sdkToken (which becomes the
     * wg-sdk-token request field / xReqSdkToken header). Hook its result and also call it
     * ourselves when a JD activity resumes, so one visit to the JD app is enough.
     */
    private void installBiometricHooks() {
        try {
            Class<?> bm = loadHostClass("com.jdjr.risk.biometric.core.BiometricManager");
            Method getCache = bm.getMethod("getCacheTokenByBizId", Context.class, String.class, String.class);
            hook(getCache).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    Object r = chain.proceed();
                    try {
                        if (r instanceof String) onWgCandidate((String) r);
                    } catch (Throwable ignored) {}
                    return r;
                }
            });
            log(4, null, TAG + "hooked BiometricManager.getCacheTokenByBizId");
        } catch (Throwable t) {
            log(5, null, TAG + "BiometricManager.getCacheTokenByBizId hook skipped: " + t);
        }
    }

    private void triggerWgFetch() {
        final Context ctx = appContext;
        if (ctx == null || hostLoader == null) return;
        if (!lastWg.isEmpty()) return;
        long now = System.currentTimeMillis();
        if (wgFetchRunning || now - lastWgFetchAt < 10000L) return;
        lastWgFetchAt = now;
        wgFetchRunning = true;
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Class<?> bmCls = loadHostClass("com.jdjr.risk.biometric.core.BiometricManager");
                    Method getInstance = bmCls.getMethod("getInstance");
                    Method getCache = bmCls.getMethod("getCacheTokenByBizId",
                            Context.class, String.class, String.class);
                    Object inst = getInstance.invoke(null);
                    log(4, null, TAG + "wg fetch via BiometricManager started");
                    for (int i = 0; i < 8; i++) {
                        try {
                            Object r = getCache.invoke(inst, ctx, "jsDefault", "");
                            if (r instanceof String) {
                                String s = ((String) r).trim();
                                if (s.startsWith("jdd01") && s.length() >= 100 && s.length() <= 600) {
                                    onWgCandidate(s);
                                    return;
                                }
                            }
                        } catch (Throwable e) {
                            if (i == 0) log(5, null, TAG + "wg fetch invoke error: " + e);
                        }
                        if (i < 7) {
                            try { Thread.sleep(1500L); } catch (InterruptedException ie) { break; }
                        }
                        if (!lastWg.isEmpty()) return;
                    }
                    log(5, null, TAG + "wg fetch gave up: BiometricManager returned no token");
                } catch (Throwable e) {
                    log(5, null, TAG + "wg fetch unavailable: " + e);
                } finally {
                    wgFetchRunning = false;
                }
            }
        }, "jdook-wg-fetch");
        t.setDaemon(true);
        t.start();
    }

    /** Same (name, value) filter used by every container hook below. */
    private void checkPair(Object n, Object v) {
        try {
            if (!(n instanceof String) || !(v instanceof String)) return;
            String name = ((String) n).trim();
            String value = ((String) v).trim();
            if (isWgKey(name)) {
                onWgCandidate(value);
                return;
            }
            onLocationField(name, value);
        } catch (Throwable ignored) {}
    }

    // The location triple (area code + real lng/lat) is kept in the JD app's own location /
    // gateway containers around every request. Those maps and JSON bodies all pass through
    // the generic sink hooks below, so collect the three fields wherever they show up.
    private void onLocationField(String name, String value) {
        if (value == null || value.isEmpty() || value.length() > 64) return;
        String key = name.toLowerCase();
        if (key.equals("area") || key.equals("gps_area") || key.equals("un_area")
                || key.equals("lbsarea") || key.equals("areacode") || key.equals("currentarea")
                || key.equals("jd_area") || key.equals("lbs_area")) {
            if (!AREA_VALUE.matcher(value).matches() || value.equals(lastArea)) return;
            lastArea = value;
            maybeLocation();
            return;
        }
        if (key.equals("lng") || key.equals("longitude") || key.equals("geolng")
                || key.equals("gclng") || key.equals("realtimelng") || key.equals("realtimelongitude")) {
            if (!COORD_VALUE.matcher(value).matches() || value.equals(lastLng)) return;
            lastLng = value;
            maybeLocation();
            return;
        }
        if (key.equals("lat") || key.equals("latitude") || key.equals("geolat")
                || key.equals("gclat") || key.equals("realtimelat") || key.equals("realtimelatitude")) {
            if (!COORD_VALUE.matcher(value).matches() || value.equals(lastLat)) return;
            lastLat = value;
            maybeLocation();
        }
    }

    private void maybeLocation() {
        if (lastArea.isEmpty() || lastLng.isEmpty() || lastLat.isEmpty()) return;
        onLocationCandidate(lastTtt, lastArea + "|" + lastLng + "|" + lastLat, false);
    }

    private void useLocationObject(Object loc) {
        if (loc == null) return;
        try {
            Class<?> c = loc.getClass();
            double lng = ((Number) c.getMethod("getLongitude").invoke(loc)).doubleValue();
            double lat = ((Number) c.getMethod("getLatitude").invoke(loc)).doubleValue();
            String lngStr = String.format(java.util.Locale.US, "%.6f", lng);
            String latStr = String.format(java.util.Locale.US, "%.6f", lat);
            if (COORD_VALUE.matcher(lngStr).matches() && COORD_VALUE.matcher(latStr).matches()
                    && !(lng == 0.0 && lat == 0.0)) {
                if (!lngStr.equals(lastLng)) lastLng = lngStr;
                if (!latStr.equals(lastLat)) lastLat = latStr;
                if (!lastArea.isEmpty()) {
                    onLocationCandidate(lastTtt, lastArea + "|" + lngStr + "|" + latStr, true);
                }
            }
        } catch (Throwable ignored) {}
    }

    private void readLocation() {
        final Context ctx = appContext;
        if (ctx == null) return;
        long now = System.currentTimeMillis();
        if (now - lastLocReadAt < 15000L) return;
        lastLocReadAt = now;
        try {
            Object lm = ctx.getSystemService(Context.LOCATION_SERVICE);
            if (lm == null) return;
            Method getLast = lm.getClass().getMethod("getLastKnownLocation", String.class);
            for (String provider : new String[]{"fused", "gps", "network", "passive"}) {
                try {
                    useLocationObject(getLast.invoke(lm, provider));
                } catch (Throwable ignored) {}
            }
        } catch (Throwable ignored) {}
    }

    /**
     * Obfuscation-proof fallbacks. JD's real app renames or wraps its HTTP stack, so instead of
     * guessing its client classes we watch the generic sinks a token has to pass through:
     * JSON bodies, parameter maps, Bundles, SharedPreferences writes, JS injection.
     */
    private void hookGenericSinks() {
        // org.json.JSONObject.put(String, Object) / putOpt(String, Object)
        for (String mName : new String[]{"put", "putOpt"}) {
            try {
                Class<?> jo = loadHostClass("org.json.JSONObject");
                Method m = jo.getMethod(mName, String.class, Object.class);
                hook(m).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            Object n = chain.getArg(0);
                            Object v = chain.getArg(1);
                            checkPair(n, v);
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked org.json.JSONObject." + mName);
            } catch (Throwable t) {
                log(5, null, TAG + "JSONObject." + mName + " hook skipped: " + t);
            }
        }

        // java.util.HashMap.put(Object, Object) — covers HashMap / LinkedHashMap parameter maps
        try {
            Class<?> hm = loadHostClass("java.util.HashMap");
            Method put = hm.getMethod("put", Object.class, Object.class);
            hook(put).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        checkPair(chain.getArg(0), chain.getArg(1));
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked java.util.HashMap.put");
        } catch (Throwable t) {
            log(5, null, TAG + "HashMap.put hook skipped: " + t);
        }

        // java.util.concurrent.ConcurrentHashMap.put(Object, Object)
        try {
            Class<?> chm = loadHostClass("java.util.concurrent.ConcurrentHashMap");
            Method put = chm.getMethod("put", Object.class, Object.class);
            hook(put).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        checkPair(chain.getArg(0), chain.getArg(1));
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked ConcurrentHashMap.put");
        } catch (Throwable t) {
            log(5, null, TAG + "ConcurrentHashMap.put hook skipped: " + t);
        }

        // android.os.Bundle.putString(String, String)
        try {
            Class<?> b = loadHostClass("android.os.Bundle");
            Method put = b.getMethod("putString", String.class, String.class);
            hook(put).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        checkPair(chain.getArg(0), chain.getArg(1));
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked Bundle.putString");
        } catch (Throwable t) {
            log(5, null, TAG + "Bundle.putString hook skipped: " + t);
        }

        // SharedPreferences storage (cached tokens / sdk state)
        for (String impl : new String[]{
                "android.app.SharedPreferencesImpl$EditorImpl",
                "android.content.SharedPreferencesImpl$EditorImpl"}) {
            try {
                Class<?> sp = loadHostClass(impl);
                Method put = sp.getMethod("putString", String.class, String.class);
                hook(put).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            checkPair(chain.getArg(0), chain.getArg(1));
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked " + impl + ".putString");
                break;
            } catch (Throwable t) {
                log(5, null, TAG + impl + " hook skipped: " + t);
            }
        }
    }

    private void hookOkHttp() {
        // 1) okhttp3.FormBody$Builder.add(name, value) — the plainest place to see the field.
        try {
            Class<?> fb = loadHostClass("okhttp3.FormBody$Builder");
            Method add = fb.getMethod("add", String.class, String.class);
            hook(add).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object n = chain.getArg(0);
                        Object v = chain.getArg(1);
                        if (n instanceof String && v instanceof String && isWgKey((String) n)) {
                            onWgCandidate((String) v);
                        }
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked okhttp3.FormBody$Builder.add");
        } catch (Throwable t) {
            log(5, null, TAG + "okhttp FormBody hook skipped: " + t);
        }

        // 2) okhttp3.Request$Builder.addHeader / header(name, value)
        for (String methodName : new String[]{"addHeader", "header"}) {
            try {
                Class<?> rb = loadHostClass("okhttp3.Request$Builder");
                Method m = rb.getMethod(methodName, String.class, String.class);
                hook(m).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            Object n = chain.getArg(0);
                            Object v = chain.getArg(1);
                            if (n instanceof String && v instanceof String && isWgKey((String) n)) {
                                onWgCandidate((String) v);
                            }
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked okhttp3.Request$Builder." + methodName);
            } catch (Throwable t) {
                log(5, null, TAG + "okhttp Request$Builder." + methodName + " hook skipped: " + t);
            }
        }

        // 3) okhttp3.Headers$Builder.add(name, value)
        try {
            Class<?> hb = loadHostClass("okhttp3.Headers$Builder");
            Method add = hb.getMethod("add", String.class, String.class);
            hook(add).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object n = chain.getArg(0);
                        Object v = chain.getArg(1);
                        if (n instanceof String && v instanceof String && isWgKey((String) n)) {
                            onWgCandidate((String) v);
                        }
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked okhttp3.Headers$Builder.add");
        } catch (Throwable t) {
            log(5, null, TAG + "okhttp Headers$Builder hook skipped: " + t);
        }

        // 4) Last resort for other body encodings: inspect the Request on RealInterceptorChain.
        try {
            final Class<?> ric = loadHostClass("okhttp3.internal.http.RealInterceptorChain");
            final Class<?> reqCls = loadHostClass("okhttp3.Request");
            Method proceed = null;
            for (Method m : ric.getDeclaredMethods()) {
                Class<?>[] ps = m.getParameterTypes();
                if ("proceed".equals(m.getName()) && ps.length == 1 && ps[0] == reqCls) {
                    proceed = m;
                    break;
                }
            }
            if (proceed != null) {
                hook(proceed).intercept(new XposedInterface.Hooker() {
                    @Override
                    public Object intercept(XposedInterface.Chain chain) throws Throwable {
                        try {
                            inspectOkHttpRequest(chain.getArg(0));
                        } catch (Throwable ignored) {}
                        return chain.proceed();
                    }
                });
                log(4, null, TAG + "hooked okhttp RealInterceptorChain.proceed");
            } else {
                log(5, null, TAG + "RealInterceptorChain.proceed(Request) not found");
            }
        } catch (Throwable t) {
            log(5, null, TAG + "okhttp chain hook skipped: " + t);
        }
    }

    private void inspectOkHttpRequest(Object request) {
        if (request == null) return;
        try {
            Class<?> rc = request.getClass();
            Object url = rc.getMethod("url").invoke(request);
            String u = String.valueOf(url);
            if (u == null || !(u.contains("jd.com") || u.contains("jingdong"))) return;
            if (!sampleLogged && u.contains("api.m.jd.com")) {
                sampleLogged = true;
                try {
                    log(4, null, TAG + "sample api request len=" + u.length() + " head=" + u.substring(0, Math.min(160, u.length())));
                } catch (Throwable ignored) {}
            }
            scanTraffic(u);
            try {
                Object headers = rc.getMethod("headers").invoke(request);
                if (headers != null) scanTraffic(String.valueOf(headers));
            } catch (Throwable ignored) {}
            Object body = rc.getMethod("body").invoke(request);
            if (body == null) return;
            if (body.getClass().getName().endsWith("FormBody")) {
                scanTraffic(String.valueOf(body));
                return;
            }
            try {
                Class<?> bufCls = loadHostClass("okio.Buffer");
                Class<?> sinkCls = loadHostClass("okio.BufferedSink");
                Object buf = bufCls.getDeclaredConstructor().newInstance();
                Method writeTo = body.getClass().getMethod("writeTo", sinkCls);
                writeTo.invoke(body, buf);
                Object text = bufCls.getMethod("readUtf8").invoke(buf);
                if (text instanceof String) scanTraffic((String) text);
            } catch (Throwable ignored) {}
        } catch (Throwable ignored) {}
    }

    private void hookWebView() {
        try {
            Class<?> wv = loadHostClass("android.webkit.WebView");
            Method loadUrl = wv.getMethod("loadUrl", String.class);
            hook(loadUrl).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object u = chain.getArg(0);
                        if (u instanceof String) scanTraffic((String) u);
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked WebView.loadUrl");
        } catch (Throwable t) {
            log(5, null, TAG + "WebView.loadUrl hook skipped: " + t);
        }
        try {
            Class<?> wv = loadHostClass("android.webkit.WebView");
            Method postUrl = wv.getMethod("postUrl", String.class, byte[].class);
            hook(postUrl).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object u = chain.getArg(0);
                        if (u instanceof String) scanTraffic((String) u);
                        Object d = chain.getArg(1);
                        if (d instanceof byte[]) {
                            scanTraffic(new String((byte[]) d, StandardCharsets.UTF_8));
                        }
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked WebView.postUrl");
        } catch (Throwable t) {
            log(5, null, TAG + "WebView.postUrl hook skipped: " + t);
        }
        try {
            Class<?> wv = loadHostClass("android.webkit.WebView");
            Method eval = wv.getMethod("evaluateJavascript", String.class,
                    Class.forName("android.webkit.ValueCallback"));
            hook(eval).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object s = chain.getArg(0);
                        if (s instanceof String) scanTraffic((String) s);
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked WebView.evaluateJavascript");
        } catch (Throwable t) {
            log(5, null, TAG + "WebView.evaluateJavascript hook skipped: " + t);
        }
    }

    private void hookUriBuilder() {
        try {
            Class<?> ub = loadHostClass("android.net.Uri$Builder");
            Method append = ub.getMethod("appendQueryParameter", String.class, String.class);
            hook(append).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    try {
                        Object n = chain.getArg(0);
                        Object v = chain.getArg(1);
                        if (n instanceof String && v instanceof String && isWgKey((String) n)) {
                            onWgCandidate((String) v);
                        }
                        if (n instanceof String && v instanceof String && "tttparams".equals(n)) {
                            String decoded = android.net.Uri.decode((String) v);
                            String sig = tttSignature(decoded);
                            if (!sig.isEmpty()) onLocationCandidate(decoded, sig, false);
                        }
                    } catch (Throwable ignored) {}
                    return chain.proceed();
                }
            });
            log(4, null, TAG + "hooked Uri$Builder.appendQueryParameter");
        } catch (Throwable t) {
            log(5, null, TAG + "Uri$Builder hook skipped: " + t);
        }
    }

    private void scanTextForWg(String text) {
        if (text == null || text.length() < 100 || !text.contains("jdd01")) return;
        try {
            Matcher m = WG_TOKEN.matcher(text);
            while (m.find()) {
                String v = m.group();
                if (v.length() >= 100 && v.length() <= 600) {
                    onWgCandidate(v);
                    return;
                }
            }
        } catch (Throwable ignored) {}
    }

    // ----------------------------------------------------------------- location capture
    //
    // The farm guard script (守护豆田) needs the account's area code plus the real lng/lat
    // that the JD app keeps sending on its gateway requests inside tttparams (base64 JSON blob,
    // in query strings / Referer headers). The cookie alone carries none of that, so sniff it
    // from the JD app's own traffic and ship the raw blob to JDOOK next to the cookie.

    private static String jsonText(String json, String key) {
        try {
            Matcher m = Pattern.compile("\"" + key + "\"\\s*:\\s*\"?([A-Za-z0-9_.\\-]+)\"?").matcher(json);
            return m.find() ? m.group(1) : null;
        } catch (Throwable t) {
            return null;
        }
    }

    private static byte[] decodeBase64(String b64) {
        try {
            int pad = (4 - b64.length() % 4) % 4;
            StringBuilder sb = new StringBuilder(b64);
            for (int i = 0; i < pad; i++) sb.append('=');
            return android.util.Base64.decode(sb.toString(), android.util.Base64.DEFAULT);
        } catch (Throwable t) {
            return null;
        }
    }

    /** Decode a percent-decoded tttparams blob and return "area|lng|lat", or "" if unusable. */
    private static String tttSignature(String rawTtt) {
        if (rawTtt == null || rawTtt.length() < 24) return "";
        try {
            int marker = rawTtt.indexOf("eyJ");
            if (marker < 0) return "";
            String b64 = rawTtt.substring(marker % 4);
            int end = b64.length();
            while (end > 0 && b64.charAt(end - 1) == '=') end--;
            b64 = b64.substring(0, end);
            byte[] data = decodeBase64(b64);
            if (data == null) {
                // Newer builds insert one noise char right before the last one.
                if (b64.length() < 4) return "";
                data = decodeBase64(b64.substring(0, b64.length() - 2) + b64.substring(b64.length() - 1));
            }
            if (data == null) return "";
            String json = new String(data, StandardCharsets.UTF_8);
            String area = null;
            for (String key : new String[]{"gps_area", "un_area", "lbsArea", "area"}) {
                String v = jsonText(json, key);
                if (v != null && AREA_VALUE.matcher(v).matches()) { area = v; break; }
            }
            String lng = jsonText(json, "lng");
            String lat = jsonText(json, "lat");
            if (area == null || lng == null || lat == null) return "";
            if (!COORD_VALUE.matcher(lng).matches() || !COORD_VALUE.matcher(lat).matches()) return "";
            return area + "|" + lng + "|" + lat;
        } catch (Throwable t) {
            return "";
        }
    }

    /** Same area and within ~2km of the last delivered fix: ignore provider drift / jitter. */
    private static boolean closeEnough(String a, String b) {
        try {
            String[] pa = a.split("\\|");
            String[] pb = b.split("\\|");
            if (pa.length < 3 || pb.length < 3) return false;
            if (!pa[0].equals(pb[0])) return false;
            double dlng = Double.parseDouble(pa[1]) - Double.parseDouble(pb[1]);
            double dlat = Double.parseDouble(pa[2]) - Double.parseDouble(pb[2]);
            return Math.abs(dlng) < 0.02 && Math.abs(dlat) < 0.02;
        } catch (Throwable t) {
            return false;
        }
    }

    private void onLocationCandidate(String ttt, String sig, boolean strong) {
        if (ttt == null || sig == null || sig.isEmpty()) return;
        long now = System.currentTimeMillis();
        if (sig.equals(lastTttSig)) {
            if (strong) haveStrongLoc = true;
            return;
        }
        if (!lastTttSig.isEmpty() && closeEnough(sig, lastTttSig)) {
            if (strong) haveStrongLoc = true;
            return;
        }
        // Sink-derived fixes can jump between cached cities; once a delivery happened (or a
        // device-GPS fix is known) only follow real moves, at most once every 5 minutes.
        if (!strong && !lastTttSig.isEmpty() && now - lastLocAcceptedAt < 300000L) return;
        lastTtt = ttt;
        lastTttSig = sig;
        lastLocAcceptedAt = now;
        if (strong) haveStrongLoc = true;
        try {
            log(4, null, TAG + "captured location " + sig + " (tttparams len=" + ttt.length() + ")");
        } catch (Throwable ignored) {}
        final Handler h = main;
        if (h != null) {
            h.post(new Runnable() {
                @Override
                public void run() {
                    try {
                        checkAndSync();
                    } catch (Throwable ignored) {}
                }
            });
        }
    }

    private void scanTextForLocation(String text) {
        if (text == null || text.length() < 24) return;
        try {
            if (text.contains("tttparams")) {
                Matcher m = TTT_PARAM.matcher(text);
                while (m.find()) {
                    String raw = m.group(1);
                    String decoded = android.net.Uri.decode(raw);
                    String sig = tttSignature(decoded);
                    if (!sig.isEmpty()) {
                        onLocationCandidate(decoded, sig, false);
                        return;
                    }
                }
                return;
            }
            // Gateway URLs from the native app also carry area / lng / lat as plain query fields.
            if (!text.contains("area=") || !(text.contains("lng=") || text.contains("lat="))) return;
            Matcher ma = Pattern.compile("[?&](?:gps_area|un_area|area)=([0-9_]{5,32})").matcher(text);
            Matcher ml = Pattern.compile("[?&](?:lng|longitude|geoLng)=(-?\\d{1,3}\\.\\d+)").matcher(text);
            Matcher mt = Pattern.compile("[?&](?:lat|latitude|geoLat)=(-?\\d{1,3}\\.\\d+)").matcher(text);
            if (ma.find() && ml.find() && mt.find()) {
                String area = ma.group(1);
                if (AREA_VALUE.matcher(area).matches()) {
                    onLocationCandidate("", area + "|" + ml.group(1) + "|" + mt.group(1), false);
                }
            }
        } catch (Throwable ignored) {}
    }

    private void scanTraffic(String text) {
        scanTextForWg(text);
        scanTextForLocation(text);
    }

    private void onWgCandidate(String value) {
        if (value == null) return;
        String v = value.trim();
        int len = v.length();
        if (len < 100 || len > 600 || !v.startsWith("jdd01")) return;
        if (v.equals(lastWg)) return;
        lastWg = v;
        retryBudget = Math.max(retryBudget, 15);
        try {
            log(4, null, TAG + "captured wg-sdk-token len=" + len);
        } catch (Throwable ignored) {}
        final Handler h = main;
        if (h != null) {
            h.post(new Runnable() {
                @Override
                public void run() {
                    try {
                        checkAndSync();
                    } catch (Throwable ignored) {}
                }
            });
        }
    }

    private void onActivityResumed(Activity activity) {
        try {
            Context ctx = activity.getApplicationContext();
            if (ctx == null) ctx = activity;
            appContext = ctx;
            installCookieHookOnce();
            long now = System.currentTimeMillis();
            if (now - lastCheckAt >= 1500L) {
                lastCheckAt = now;
                checkAndSync();
            }
            // On a cold start the WebView cookie store may still be empty on the first resume,
            // and the next activity resume falls inside the throttle window, so retry later.
            retryBudget = Math.max(retryBudget, 12);
            scheduleRetry(2000L);
            triggerWgFetch();
            readLocation();
        } catch (Throwable t) {
            try {
                log(5, null, TAG + "resume check failed: " + t);
            } catch (Throwable ignored) {}
        }
    }

    private final Runnable retryCheck = new Runnable() {
        @Override
        public void run() {
            retryPosted = false;
            try {
                checkAndSync();
            } catch (Throwable ignored) {}
        }
    };

    private void scheduleRetry(long delayMs) {
        if (!lastSynced.isEmpty()) return;
        Handler h = main;
        if (h == null || retryPosted) return;
        retryPosted = true;
        h.postDelayed(retryCheck, delayMs);
    }

    /** Best effort: catch the moment the host writes pt_key into its WebView cookie jar. */
    private void installCookieHookOnce() {
        if (cookieHookTried) return;
        cookieHookTried = true;
        try {
            final CookieManager cm = CookieManager.getInstance();
            if (cm == null) return;
            Method setCookie = cm.getClass().getMethod("setCookie", String.class, String.class);
            hook(setCookie).intercept(new XposedInterface.Hooker() {
                @Override
                public Object intercept(XposedInterface.Chain chain) throws Throwable {
                    String value = null;
                    try {
                        Object v = chain.getArg(1);
                        if (v instanceof String) value = (String) v;
                    } catch (Throwable ignored) {}
                    Object result = chain.proceed();
                    if (value != null && value.contains("pt_key=")) {
                        final Handler h = main;
                        if (h != null) {
                            h.post(new Runnable() {
                                @Override
                                public void run() {
                                    try {
                                        checkAndSync();
                                    } catch (Throwable ignored) {}
                                }
                            });
                        }
                    }
                    return result;
                }
            });
            log(4, null, TAG + "cookie hook on " + cm.getClass().getName());
        } catch (Throwable t) {
            try {
                log(5, null, TAG + "cookie hook skipped: " + t);
            } catch (Throwable ignored) {}
        }
    }

    private boolean autoSyncEnabled() {
        try {
            SharedPreferences prefs = getRemotePreferences(CFG_GROUP);
            if (prefs != null) return prefs.getBoolean(KEY_AUTO_SYNC, true);
        } catch (Throwable ignored) {}
        return true;
    }

    private void checkAndSync() {
        Context ctx = appContext;
        if (ctx == null) return;
        if (!autoSyncEnabled()) return;
        CookieManager cm = CookieManager.getInstance();
        if (cm == null) return;
        String key = null;
        String pin = null;
        for (String url : COOKIE_URLS) {
            String raw;
            try {
                raw = cm.getCookie(url);
            } catch (Throwable t) {
                continue;
            }
            if (raw == null || raw.isEmpty()) continue;
            String k = find(PT_KEY, raw);
            String p = find(PT_PIN, raw);
            if (k != null && p != null) {
                key = k;
                pin = p;
                break;
            }
        }
        if (key == null || pin == null) return;
        String wg = lastWg;
        String ttt = lastTtt;
        String loc = lastTttSig;
        String sig = pin + "|" + key + (wg.isEmpty() ? "" : "|" + wg)
                + (loc.isEmpty() ? "" : "|" + loc);
        if (sig.equals(lastSynced)) return;
        if (!delivering.compareAndSet(false, true)) return;
        final String fSig = sig;
        final String fKey = key;
        final String fPin = pin;
        final String fWg = wg;
        final String fTtt = ttt;
        final String fLoc = loc;
        final String cookie = "pt_key=" + key + "; pt_pin=" + pin + ";";
        try {
            new Thread(() -> deliver(ctx, cookie, fKey, fPin, fWg, fTtt, fLoc, fSig),
                    "jdook-deliver").start();
        } catch (Throwable t) {
            delivering.set(false);
        }
    }

    /**
     * Runs off the main thread: the provider call blocks until the JDOOK app reports a real
     * import result, so it must never run on the host UI thread.
     */
    private void deliver(Context ctx, String cookie, String key, String pin,
                         String wg, String ttt, String loc, String sig) {
        boolean confirmed = false;
        try {
            // Preferred: a ContentProvider call reports success only when the app process really
            // handled the import. If the ROM blocks the wake-up the call throws or returns false,
            // lastSynced stays empty and retries keep going until the app becomes reachable.
            try {
                android.os.Bundle args = new android.os.Bundle();
                args.putString("cookie", cookie);
                if (!wg.isEmpty()) args.putString("wg_token", wg);
                if (!ttt.isEmpty()) args.putString("tttparams", ttt);
                if (!loc.isEmpty()) args.putString("loc", loc);
                android.os.Bundle out = ctx.getContentResolver().call(
                        android.net.Uri.parse("content://com.jdook.local.capture"), "import", null, args);
                confirmed = out != null && out.getBoolean("ok", false);
            } catch (Throwable t) {
                try {
                    log(5, null, TAG + "provider notify failed: " + t);
                } catch (Throwable ignored) {}
            }
            // Fallback broadcast, also covers app builds without the provider.
            if (!confirmed) {
                try {
                    Intent i = new Intent(ACTION);
                    i.setClassName(RECEIVER_PKG, RECEIVER_CLS);
                    i.putExtra("cookie", cookie);
                    i.putExtra("pt_key", key);
                    i.putExtra("pt_pin", pin);
                    if (!wg.isEmpty()) i.putExtra("wg_token", wg);
                    if (!ttt.isEmpty()) i.putExtra("tttparams", ttt);
                    if (!loc.isEmpty()) i.putExtra("loc", loc);
                    i.addFlags(Intent.FLAG_INCLUDE_STOPPED_PACKAGES);
                    ctx.sendBroadcast(i);
                } catch (Throwable t) {
                    try {
                        log(6, null, TAG + "send broadcast failed", t);
                    } catch (Throwable ignored) {}
                }
            }
            if (confirmed) lastSynced = sig;
            try {
                log(4, null, TAG + "cookie for " + pin + (confirmed ? " delivered" : " sent, unconfirmed")
                        + (wg.isEmpty() ? "" : " (with wg-sdk-token len=" + wg.length() + ")")
                        + (loc.isEmpty() ? "" : " (with location " + loc + ")"));
            } catch (Throwable ignored) {}
        } finally {
            delivering.set(false);
            Handler h = main;
            if (h != null) {
                if (confirmed) {
                    // A newer cookie may have been captured while this delivery was running.
                    h.post(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                checkAndSync();
                            } catch (Throwable ignored) {}
                        }
                    });
                } else if (retryBudget > 0) {
                    retryBudget--;
                    h.post(new Runnable() {
                        @Override
                        public void run() {
                            scheduleRetry(3000L);
                        }
                    });
                }
            }
        }
    }

    private static String find(Pattern p, String text) {
        Matcher m = p.matcher(text);
        if (m.find()) {
            String v = m.group(1);
            if (v != null) return v.trim();
        }
        return null;
    }
}
