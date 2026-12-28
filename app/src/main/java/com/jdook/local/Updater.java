package com.jdook.local;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.core.content.FileProvider;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Iterator;

/**
 * 云更新：脚本从仓库 main 分支的 app/src/main/assets 同步，APK 从 GitHub Releases 下载。
 * 仓库：https://github.com/Guozirs/JDOOK-Local
 */
final class Updater {
    static final String OWNER = "Guozirs";
    static final String REPO = "JDOOK-Local";
    static final String BRANCH = "main";
    static final String ASSET_BASE =
            "https://raw.githubusercontent.com/" + OWNER + "/" + REPO + "/" + BRANCH + "/app/src/main/assets/";
    static final String MANIFEST_URL =
            "https://raw.githubusercontent.com/" + OWNER + "/" + REPO + "/" + BRANCH + "/cloud/manifest.json";
    static final String RELEASE_API =
            "https://api.github.com/repos/" + OWNER + "/" + REPO + "/releases/latest";
    private static final String UA = "JDOOK-Local";

    private Updater() {
    }

    // ------------------------------------------------------------------ scripts

    /**
     * 拉取 manifest，按 sha256 对比本地文件；manifest 版本高于本地已知版本时做完整同步，
     * 否则只补回缺失文件。返回给人看的结果文字。
     */
    static String updateScripts(Context ctx) throws Exception {
        File filesDir = ctx.getFilesDir();
        JSONObject manifest = new JSONObject(httpGetString(MANIFEST_URL, null));
        String version = manifest.optString("version", "").trim();
        JSONObject files = manifest.optJSONObject("files");
        if (files == null) throw new IOException("manifest 格式不对");
        File cloudVer = new File(filesDir, ".cloud_version");
        String applied = cloudVer.isFile() ? Backend.readTextFile(cloudVer).trim() : "";
        String known = Backend.SCRIPTS_VERSION;
        if (!applied.isEmpty() && compareVersion(applied, known) > 0) known = applied;
        boolean full = compareVersion(version, known) > 0;

        int updated = 0;
        int restored = 0;
        int failed = 0;
        Iterator<String> keys = files.keys();
        while (keys.hasNext()) {
            String rel = keys.next();
            if (rel.startsWith("/") || rel.contains("..") || rel.contains("\\")) continue;
            String want = files.optString(rel, "").trim();
            if (want.isEmpty()) continue;
            File dst = new File(filesDir, rel);
            boolean exists = dst.isFile();
            if (exists) {
                if (!full) continue;
                if (want.equalsIgnoreCase(sha256(dst))) continue;
            }
            try {
                byte[] data = httpGetBytes(ASSET_BASE + rel, 64 * 1024 * 1024);
                if (!want.equalsIgnoreCase(sha256(data))) {
                    failed++;
                    continue;
                }
                writeAtomic(dst, data);
                if (exists) updated++;
                else restored++;
            } catch (Exception e) {
                failed++;
            }
        }
        if (full && failed == 0 && !version.isEmpty()) {
            writeAtomic(cloudVer, version.getBytes(StandardCharsets.UTF_8));
        }
        StringBuilder sb = new StringBuilder();
        if (updated > 0 || restored > 0) {
            sb.append("脚本已云更新（v").append(version).append("）：");
            if (updated > 0) sb.append("更新 ").append(updated).append(" 个");
            if (restored > 0) {
                if (updated > 0) sb.append("，");
                sb.append("补回 ").append(restored).append(" 个");
            }
            sb.append("文件");
        } else {
            sb.append("脚本已是最新（v").append(version.isEmpty() ? known : version).append("）");
        }
        if (failed > 0) sb.append("，").append(failed).append(" 个文件同步失败");
        return sb.toString();
    }

    // ------------------------------------------------------------------ app release

    static JSONObject latestRelease() throws Exception {
        return new JSONObject(httpGetString(RELEASE_API, "application/vnd.github+json"));
    }

    static String releaseTag(JSONObject release) {
        if (release == null) return "";
        return release.optString("tag_name", "").trim();
    }

    static String releaseNotes(JSONObject release) {
        if (release == null) return "";
        return release.optString("body", "").trim();
    }

    static String pickApkUrl(JSONObject release) {
        if (release == null) return "";
        JSONArray assets = release.optJSONArray("assets");
        if (assets == null) return "";
        String fallback = "";
        for (int i = 0; i < assets.length(); i++) {
            JSONObject a = assets.optJSONObject(i);
            if (a == null) continue;
            String name = a.optString("name", "");
            String url = a.optString("browser_download_url", "");
            if (url.isEmpty() || !name.toLowerCase().endsWith(".apk")) continue;
            if (name.contains("release") || name.contains("JDOOK")) return url;
            if (fallback.isEmpty()) fallback = url;
        }
        return fallback;
    }

    static String currentVersionName(Context ctx) {
        try {
            PackageInfo info = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return info.versionName == null ? "" : info.versionName;
        } catch (Exception e) {
            return "";
        }
    }

    static String downloadApk(Context ctx, String url, String tag) throws Exception {
        File dir = new File(ctx.getCacheDir(), "update");
        if (dir.exists()) {
            File[] old = dir.listFiles();
            if (old != null) {
                for (File f : old) {
                    //noinspection ResultOfMethodCallIgnored
                    f.delete();
                }
            }
        } else {
            //noinspection ResultOfMethodCallIgnored
            dir.mkdirs();
        }
        String safe = tag.replaceAll("[^0-9A-Za-z._-]", "_");
        if (safe.isEmpty()) safe = "latest";
        File dst = new File(dir, "JDOOK-" + safe + ".apk");
        byte[] data = httpGetBytes(url, 256 * 1024 * 1024);
        writeAtomic(dst, data);
        return dst.getAbsolutePath();
    }

    static boolean canInstall(Context ctx) {
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                return ctx.getPackageManager().canRequestPackageInstalls();
            } catch (Exception e) {
                return false;
            }
        }
        return true;
    }

    static void openInstallPermission(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) return;
        try {
            Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + ctx.getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
        } catch (Throwable ignored) {
        }
    }

    static void installApk(Context ctx, String path) {
        File f = new File(path);
        Uri uri = FileProvider.getUriForFile(ctx, ctx.getPackageName() + ".fileprovider", f);
        Intent i = new Intent(Intent.ACTION_VIEW);
        i.setDataAndType(uri, "application/vnd.android.package-archive");
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(i);
    }

    // ------------------------------------------------------------------ helpers

    /** 语义化比较，返回 -1 / 0 / 1；忽略前缀 v。 */
    static int compareVersion(String a, String b) {
        String[] pa = parts(a);
        String[] pb = parts(b);
        int n = Math.max(pa.length, pb.length);
        for (int i = 0; i < n; i++) {
            int x = i < pa.length ? parseInt(pa[i]) : 0;
            int y = i < pb.length ? parseInt(pb[i]) : 0;
            if (x != y) return x < y ? -1 : 1;
        }
        return 0;
    }

    private static String[] parts(String v) {
        String s = v == null ? "" : v.trim();
        if (s.startsWith("v") || s.startsWith("V")) s = s.substring(1);
        if (s.isEmpty()) return new String[0];
        return s.split("[^0-9]+");
    }

    private static int parseInt(String s) {
        try {
            return Integer.parseInt(s);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static InputStream openStream(String url, String accept, int connectMs, int readMs) throws IOException {
        URL u = new URL(url);
        HttpURLConnection conn = null;
        for (int hop = 0; hop < 6; hop++) {
            conn = (HttpURLConnection) u.openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(connectMs);
            conn.setReadTimeout(readMs);
            conn.setRequestProperty("User-Agent", UA);
            if (accept != null) conn.setRequestProperty("Accept", accept);
            int code = conn.getResponseCode();
            if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                String loc = conn.getHeaderField("Location");
                conn.disconnect();
                if (loc == null) throw new IOException("HTTP " + code + " 无跳转地址");
                u = new URL(u, loc);
                continue;
            }
            if (code < 200 || code >= 300) {
                String msg = "HTTP " + code;
                conn.disconnect();
                if (code == 404) msg += "（仓库或文件不存在）";
                if (code == 403) msg += "（GitHub API 限流，稍后再试）";
                throw new IOException(msg);
            }
            return conn.getInputStream();
        }
        throw new IOException("跳转次数过多");
    }

    private static String httpGetString(String url, String accept) throws Exception {
        try (InputStream in = openStream(url, accept, 15000, 30000)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static byte[] httpGetBytes(String url, int maxBytes) throws Exception {
        try (InputStream in = openStream(url, null, 20000, 60000)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[32768];
            int n;
            while ((n = in.read(buf)) > 0) {
                if (out.size() + n > maxBytes) throw new IOException("文件过大");
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        }
    }

    private static void writeAtomic(File dst, byte[] data) throws IOException {
        File parent = dst.getParentFile();
        if (parent != null && !parent.exists()) {
            //noinspection ResultOfMethodCallIgnored
            parent.mkdirs();
        }
        File tmp = new File(parent, dst.getName() + ".tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(data);
            out.flush();
            out.getFD().sync();
        }
        if (dst.exists() && !dst.delete()) {
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
            throw new IOException("无法覆盖 " + dst.getName());
        }
        if (!tmp.renameTo(dst)) {
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
            throw new IOException("无法写入 " + dst.getName());
        }
    }

    private static String sha256(File f) {
        try (FileInputStream in = new FileInputStream(f)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
            return hex(md.digest());
        } catch (Exception e) {
            return "";
        }
    }

    private static String sha256(byte[] data) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return hex(md.digest(data));
        } catch (Exception e) {
            return "";
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }
}
