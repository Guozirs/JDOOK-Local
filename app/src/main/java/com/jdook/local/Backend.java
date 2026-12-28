package com.jdook.local;

import android.content.Context;
import android.os.Build;
import android.util.Log;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;

/** Shared startup for the embedded Python engine, used by the UI and by external imports. */
final class Backend {
    private static final String TAG = "JdookLocal";
    static final String SCRIPTS_VERSION = "1.0.3";

    private Backend() {}

    /** Starts Chaquopy, copies scripts if needed and calls runner.init. Thread-safe. */
    static synchronized String ensure(Context context) throws Exception {
        Context app = context.getApplicationContext();
        if (app == null) app = context;
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(app));
        }
        String filesDir = app.getFilesDir().getAbsolutePath();
        copyAssetsIfNeeded(app, filesDir);
        JSONObject dev = new JSONObject();
        dev.put("brand", Build.BRAND == null ? "google" : Build.BRAND);
        dev.put("model", Build.MODEL == null ? "Pixel 7" : Build.MODEL);
        dev.put("release", Build.VERSION.RELEASE == null ? "14" : Build.VERSION.RELEASE);
        dev.put("sdk", Build.VERSION.SDK_INT);
        return Python.getInstance().getModule("runner")
                .callAttr("init", filesDir, dev.toString()).toString();
    }

    private static void copyAssetsIfNeeded(Context ctx, String filesDir) throws IOException {
        File dstRoot = new File(filesDir, "jdook");
        File marker = new File(filesDir, ".scripts_version");
        File tasks = new File(filesDir, "tasks.json");
        if (dstRoot.isDirectory() && tasks.isFile() && marker.isFile()) {
            String have = readTextFile(marker).trim();
            if (SCRIPTS_VERSION.equals(have)) return;
        }
        copyAssetFile(ctx, "tasks.json", tasks);
        if (dstRoot.exists()) {
            File[] children = dstRoot.listFiles();
            if (children != null) {
                for (File child : children) {
                    if ("cache".equals(child.getName())) continue;
                    deleteRecursive(child);
                }
            }
        } else {
            //noinspection ResultOfMethodCallIgnored
            dstRoot.mkdirs();
        }
        copyAssetDir(ctx, "jdook", dstRoot);
        writeTextFile(marker, SCRIPTS_VERSION);
    }

    private static void copyAssetFile(Context ctx, String assetPath, File dst) throws IOException {
        if (dst.getParentFile() != null) dst.getParentFile().mkdirs();
        try (InputStream in = ctx.getAssets().open(assetPath);
             FileOutputStream out = new FileOutputStream(dst)) {
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        }
    }

    private static void copyAssetDir(Context ctx, String assetDir, File dstDir) throws IOException {
        String[] names = ctx.getAssets().list(assetDir);
        if (names == null) return;
        if (!dstDir.exists()) dstDir.mkdirs();
        for (String name : names) {
            String childAsset = assetDir + "/" + name;
            String[] sub = ctx.getAssets().list(childAsset);
            File childDst = new File(dstDir, name);
            if (sub != null && sub.length > 0) {
                copyAssetDir(ctx, childAsset, childDst);
            } else {
                copyAssetFile(ctx, childAsset, childDst);
            }
        }
    }

    private static void deleteRecursive(File f) {
        if (f.isDirectory()) {
            File[] children = f.listFiles();
            if (children != null) for (File c : children) deleteRecursive(c);
        }
        //noinspection ResultOfMethodCallIgnored
        f.delete();
    }

    static String readTextFile(File f) {
        StringBuilder sb = new StringBuilder();
        try (BufferedReader r = new BufferedReader(new InputStreamReader(new FileInputStream(f), StandardCharsets.UTF_8))) {
            String line;
            while ((line = r.readLine()) != null) sb.append(line);
        } catch (IOException ignored) {}
        return sb.toString();
    }

    private static void writeTextFile(File f, String text) throws IOException {
        try (OutputStreamWriter w = new OutputStreamWriter(new FileOutputStream(f), StandardCharsets.UTF_8)) {
            w.write(text);
        }
    }

    static void logError(String msg, Throwable t) {
        Log.e(TAG, msg, t);
    }
}
