package com.jdook.local;

import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.widget.Toast;

import com.chaquo.python.Python;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Receives cookies captured in the JD app by the LSPosed module and imports them as accounts.
 * Safe to call from any app process state; starts the Python backend on demand.
 */
public class CookieReceiver extends android.content.BroadcastReceiver {
    private static final String TAG = "JdookLocal";
    public static final String ACTION = "com.jdook.local.action.IMPORT_COOKIE";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null) return;
        // Android 16+: only accept imports coming from the JD app (where the module runs)
        if (Build.VERSION.SDK_INT >= 36) {
            try {
                String from = getSentFromPackage();
                if (from != null && !"com.jingdong.app.mall".equals(from)
                        && !"com.jdook.local".equals(from)) {
                    Log.w(TAG, "drop cookie broadcast from " + from);
                    return;
                }
            } catch (Throwable ignored) {}
        }
        String cookie = intent.getStringExtra("cookie");
        if (cookie == null) {
            String k = intent.getStringExtra("pt_key");
            String p = intent.getStringExtra("pt_pin");
            if (k != null && p != null) cookie = "pt_key=" + k + "; pt_pin=" + p + ";";
        }
        if (cookie == null || !cookie.contains("pt_key=") || !cookie.contains("pt_pin=")) return;
        final PendingResult pending = goAsync();
        importAsync(context, cookie, intent.getStringExtra("wg_token"), intent.getStringExtra("tttparams"),
                intent.getStringExtra("loc"), () -> {
            try {
                pending.finish();
            } catch (Throwable ignored) {}
        });
    }

    /** Imports one captured cookie synchronously. Returns the runner result, or null on failure. */
    static JSONObject importBlocking(Context context, String cookie, String wgRaw, String tttRaw, String locRaw) {
        if (context == null || cookie == null) return null;
        String wg = wgRaw == null ? null : wgRaw.trim();
        if (wg != null && (!wg.startsWith("jdd01") || wg.length() < 100 || wg.length() > 600)) wg = null;
        String ttt = tttRaw == null ? null : tttRaw.trim();
        if (ttt != null && (ttt.length() < 30 || ttt.length() > 4000)) ttt = null;
        String loc = locRaw == null ? null : locRaw.trim();
        if (loc != null && !loc.matches("\\d{1,4}(?:_\\d{1,7}){2,3}\\|-?\\d{1,3}\\.\\d+\\|-?\\d{1,3}\\.\\d+")) loc = null;
        final boolean hasWg = wg != null;
        JSONObject extras = new JSONObject();
        try {
            if (hasWg) extras.put("wg_token", wg);
            if (ttt != null) extras.put("tttparams", ttt);
            if (loc != null) extras.put("loc", loc);
        } catch (Throwable ignored) {}
        final String extrasJson = extras.toString();
        final Context appCtx = context.getApplicationContext() == null ? context : context.getApplicationContext();
        try {
            Backend.ensure(appCtx);
            String res = Python.getInstance().getModule("runner")
                    .callAttr("add_account", cookie, extrasJson).toString();
            Log.i(TAG, "CookieReceiver imported: " + res);
            JSONObject obj = new JSONObject(res);
            JSONArray results = obj.optJSONArray("results");
            if (results != null && results.length() > 0) {
                final StringBuilder pins = new StringBuilder();
                boolean okAny = false;
                boolean locAny = false;
                for (int i = 0; i < results.length(); i++) {
                    JSONObject r = results.optJSONObject(i);
                    if (r == null) continue;
                    if (pins.length() > 0) pins.append("、");
                    pins.append(r.optString("pin"));
                    if (r.optBoolean("ok")) okAny = true;
                    if (r.optBoolean("has_loc")) locAny = true;
                }
                StringBuilder tags = new StringBuilder();
                if (hasWg) tags.append("含 wg-sdk-token");
                if (locAny) {
                    if (tags.length() > 0) tags.append("、");
                    tags.append("含定位");
                }
                final String text = "JDOOK 已同步京东账号：" + pins
                        + (tags.length() > 0 ? "（" + tags + "）" : "")
                        + (okAny ? "" : "（设备令牌将在打开应用后获取）");
                new Handler(Looper.getMainLooper()).post(() ->
                        Toast.makeText(appCtx, text, Toast.LENGTH_LONG).show());
            }
            return obj;
        } catch (Throwable t) {
            Log.w(TAG, "CookieReceiver import failed", t);
            return null;
        }
    }

    /** True when at least one account was persisted by the runner. */
    static boolean importOk(JSONObject obj) {
        if (obj == null) return false;
        JSONArray results = obj.optJSONArray("results");
        if (results == null) return obj.optBoolean("ok", false);
        for (int i = 0; i < results.length(); i++) {
            JSONObject r = results.optJSONObject(i);
            if (r != null && !r.optString("pin").isEmpty()) return true;
        }
        return false;
    }

    /** Imports one captured cookie (with optional wg-sdk-token / tttparams) off the main thread. */
    static void importAsync(Context context, String cookie, String wgRaw, String tttRaw, String locRaw, Runnable onDone) {
        if (context == null || cookie == null) {
            if (onDone != null) onDone.run();
            return;
        }
        final Context appCtx = context.getApplicationContext() == null ? context : context.getApplicationContext();
        new Thread(() -> {
            try {
                importBlocking(appCtx, cookie, wgRaw, tttRaw, locRaw);
            } finally {
                if (onDone != null) onDone.run();
            }
        }, "jdook-import").start();
    }
}
