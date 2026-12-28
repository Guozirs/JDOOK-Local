package com.jdook.local;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;

import io.github.libxposed.service.XposedService;
import io.github.libxposed.service.XposedServiceHelper;

/**
 * App-side connection to the Xposed framework (libxposed API 102 service library).
 * Detects whether the JDOOK module is active and shares config with the hook side through
 * RemotePreferences (app writes, hooked apps can only read).
 */
final class XposedManager {
    private static final String TAG = "JdookLocal";
    static final String CFG_GROUP = "jdook_cfg";
    static final String KEY_AUTO_SYNC = "auto_sync";
    private static final String LOCAL_PREFS = "jdook";

    private static final Object LOCK = new Object();
    private static boolean inited = false;
    private static XposedService service;
    private static boolean hasPending = false;
    private static boolean pendingAutoSync = true;
    private static Runnable listener;

    private XposedManager() {}

    static void init(Context context) {
        synchronized (LOCK) {
            if (inited) return;
            inited = true;
        }
        try {
            XposedServiceHelper.registerListener(new XposedServiceHelper.OnServiceListener() {
                @Override
                public void onServiceBind(XposedService s) {
                    Log.i(TAG, "XposedService bound: " + (s == null ? "null" : s.getFrameworkName() + " " + s.getFrameworkVersion()));
                    synchronized (LOCK) {
                        service = s;
                    }
                    pushAutoSync(s);
                    notifyChanged();
                }

                @Override
                public void onServiceDied(XposedService s) {
                    Log.i(TAG, "XposedService died");
                    synchronized (LOCK) {
                        if (service == s) service = null;
                    }
                    notifyChanged();
                }
            });
        } catch (Throwable t) {
            Log.w(TAG, "XposedServiceHelper init failed: " + t);
        }
    }

    private static void pushAutoSync(XposedService s) {
        try {
            SharedPreferences sp = s.getRemotePreferences(CFG_GROUP);
            boolean value;
            boolean write;
            synchronized (LOCK) {
                write = hasPending;
                value = hasPending ? pendingAutoSync : sp.getBoolean(KEY_AUTO_SYNC, true);
                hasPending = false;
            }
            if (write || !sp.contains(KEY_AUTO_SYNC)) {
                sp.edit().putBoolean(KEY_AUTO_SYNC, value).apply();
            }
        } catch (Throwable t) {
            Log.w(TAG, "remote prefs failed: " + t);
        }
    }

    static boolean isActive() {
        synchronized (LOCK) {
            return service != null;
        }
    }

    static boolean getAutoSync(Context ctx) {
        synchronized (LOCK) {
            if (service != null) {
                try {
                    return service.getRemotePreferences(CFG_GROUP).getBoolean(KEY_AUTO_SYNC, true);
                } catch (Throwable ignored) {}
            }
            if (inited && hasPending) return pendingAutoSync;
        }
        return ctx.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE)
                .getBoolean(KEY_AUTO_SYNC, true);
    }

    static void setAutoSync(Context ctx, boolean value) {
        ctx.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE)
                .edit().putBoolean(KEY_AUTO_SYNC, value).apply();
        XposedService s;
        synchronized (LOCK) {
            s = service;
            if (s == null) {
                pendingAutoSync = value;
                hasPending = true;
            }
        }
        if (s != null) {
            try {
                s.getRemotePreferences(CFG_GROUP).edit().putBoolean(KEY_AUTO_SYNC, value).apply();
            } catch (Throwable t) {
                Log.w(TAG, "write remote prefs failed: " + t);
            }
        }
    }

    static void setChangeListener(Runnable r) {
        synchronized (LOCK) {
            listener = r;
        }
    }

    private static void notifyChanged() {
        Runnable r;
        synchronized (LOCK) {
            r = listener;
        }
        if (r != null) {
            try {
                r.run();
            } catch (Throwable ignored) {}
        }
    }
}
