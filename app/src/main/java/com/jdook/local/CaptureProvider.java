package com.jdook.local;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;

/**
 * Binder entry for the LSPosed module: a ContentProvider call starts this process even when
 * OEM ROMs block broadcasts from waking a stopped app, so captured cookies still reach the app.
 */
public class CaptureProvider extends ContentProvider {
    static final String AUTHORITY = "com.jdook.local.capture";
    static final Uri URI = Uri.parse("content://" + AUTHORITY);

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        boolean ok = false;
        if ("import".equals(method) && extras != null) {
            String cookie = extras.getString("cookie");
            String wg = extras.getString("wg_token");
            String ttt = extras.getString("tttparams");
            String loc = extras.getString("loc");
            if (cookie != null && cookie.contains("pt_key=") && cookie.contains("pt_pin=")) {
                org.json.JSONObject res = CookieReceiver.importBlocking(getContext(), cookie, wg, ttt, loc);
                ok = CookieReceiver.importOk(res);
            }
        }
        Bundle out = new Bundle();
        out.putBoolean("ok", ok);
        return out;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
