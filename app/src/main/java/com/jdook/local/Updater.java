package com.jdook.local;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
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
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.concurrent.atomic.AtomicInteger;

final class Updater {
    static final String OWNER = "Guozirs";
    static final String REPO = "JDOOK-Local";
    static final String BRANCH = "main";
    private static final String RAW_ROOT =
            "https://raw.githubusercontent.com/" + OWNER + "/" + REPO + "/" + BRANCH + "/";
    static final String RELEASE_API =
            "https://api.github.com/repos/" + OWNER + "/" + REPO + "/releases/latest";
    private static final String RELEASE_WEB =
            "https://github.com/" + OWNER + "/" + REPO + "/releases/latest";
    private static final String PREFS = "jdook";
    private static final String PREF_SOURCE = "cloud_source";
    private static final String UA = "JDOOK-Local";

    // Ordered update sources. The first reachable one is cached in prefs and tried first later.
    private static final String[] SOURCE_NAMES = {
            "github", "jsdelivr-fastly", "jsdelivr-gcore", "jsdelivr-cdn", "gh-proxy", "ghproxy.net"
    };
    private static final String[] SOURCE_BASES = {
            RAW_ROOT,
            "https://fastly.jsdelivr.net/gh/" + OWNER + "/" + REPO + "@" + BRANCH + "/",
            "https://gcore.jsdelivr.net/gh/" + OWNER + "/" + REPO + "@" + BRANCH + "/",
            "https://cdn.jsdelivr.net/gh/" + OWNER + "/" + REPO + "@" + BRANCH + "/",
            "https://gh-proxy.com/https://raw.githubusercontent.com/" + OWNER + "/" + REPO + "/" + BRANCH + "/",
            "https://ghproxy.net/https://raw.githubusercontent.com/" + OWNER + "/" + REPO + "/" + BRANCH + "/"
    };
    private static final String[] APK_MIRROR_PREFIXES = {
            "https://gh-proxy.com/", "https://ghproxy.net/"
    };
    // Live sources are queried first so a stale CDN cache never hides a new manifest.
    private static final int[][] SOURCE_GROUPS = {
            {0, 4, 5},
            {1, 2, 3}
    };

    private Updater() {
    }

    private static final class SourceResult {
        final int source;
        final String text;
        final Exception error;

        SourceResult(int source, String text, Exception error) {
            this.source = source;
            this.text = text;
            this.error = error;
        }
    }

    private static final class SourceHit {
        final String text;
        final int source;

        SourceHit(String text, int source) {
            this.text = text;
            this.source = source;
        }
    }

    // ------------------------------------------------------------------ scripts

    /**
     * Fetch manifest from the fastest reachable mirror, compare sha256 with local files,
     * and download only missing or changed files. Returns a user-facing result string.
     */
    static String updateScripts(Context ctx) throws Exception {
        File filesDir = ctx.getFilesDir();
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        int preferred = sp.getInt(PREF_SOURCE, 0);
        if (preferred < 0 || preferred >= SOURCE_BASES.length) preferred = 0;

        SourceHit hit = fetchManifest(preferred);
        int source = hit.source;
        JSONObject manifest = new JSONObject(hit.text);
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
                byte[] data = fetchAsset("app/src/main/assets/" + rel, 64 * 1024 * 1024, source, want);
                writeAtomic(dst, data);
                if (exists) updated++;
                else restored++;
            } catch (Exception e) {
                failed++;
            }
        }
        if (updated > 0 || restored > 0 || failed == 0) {
            sp.edit().putInt(PREF_SOURCE, source).apply();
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

    private static SourceHit fetchManifest(int preferred) throws Exception {
        StringBuilder detail = new StringBuilder();
        for (int[] group : SOURCE_GROUPS) {
            try {
                return fetchGroup(group, preferred, detail);
            } catch (Exception ignored) {
            }
        }
        throw new IOException("所有更新源均不可用（" + detail + "）");
    }

    private static SourceHit fetchGroup(int[] group, int preferred, StringBuilder detail) throws Exception {
        int n = group.length;
        ExecutorService pool = Executors.newFixedThreadPool(n, fetchThreadFactory());
        ExecutorCompletionService<SourceResult> ecs = new ExecutorCompletionService<>(pool);
        List<Future<SourceResult>> futures = new ArrayList<>(n);
        try {
            for (int src : orderWithin(group, preferred)) {
                final int idx = src;
                futures.add(ecs.submit(() -> {
                    try {
                        String text = httpGetString(SOURCE_BASES[idx] + "cloud/manifest.json", null, 6000, 12000);
                        return new SourceResult(idx, text, null);
                    } catch (Exception e) {
                        return new SourceResult(idx, null, e);
                    }
                }));
            }
            for (int i = 0; i < n; i++) {
                SourceResult r = ecs.take().get();
                if (r.error == null) return new SourceHit(r.text, r.source);
            }
        } finally {
            pool.shutdownNow();
        }
        for (Future<SourceResult> f : futures) {
            try {
                SourceResult r = f.get();
                if (detail.length() > 0) detail.append("；");
                detail.append(SOURCE_NAMES[r.source]).append(": ").append(shortErr(r.error));
            } catch (Exception e) {
                if (detail.length() > 0) detail.append("；");
                detail.append(shortErr(e));
            }
        }
        throw new IOException(detail.toString());
    }

    private static int[] orderWithin(int[] group, int preferred) {
        int[] order = new int[group.length];
        int k = 0;
        boolean hasPreferred = false;
        for (int idx : group) {
            if (idx == preferred) hasPreferred = true;
        }
        if (hasPreferred) order[k++] = preferred;
        for (int idx : group) {
            if (idx == preferred) continue;
            order[k++] = idx;
        }
        return order;
    }

    private static byte[] fetchAsset(String path, int maxBytes, int preferred, String wantSha) throws Exception {
        Exception last = null;
        StringBuilder detail = new StringBuilder();
        for (int idx : sourceOrder(preferred)) {
            try {
                byte[] data = httpGetBytes(SOURCE_BASES[idx] + path, maxBytes, 8000, 25000);
                if (wantSha != null && !wantSha.isEmpty() && !wantSha.equalsIgnoreCase(sha256(data))) {
                    last = new IOException("校验不一致");
                    if (detail.length() > 0) detail.append("；");
                    detail.append(SOURCE_NAMES[idx]).append(": 校验不一致");
                    continue;
                }
                return data;
            } catch (Exception e) {
                last = e;
                if (detail.length() > 0) detail.append("；");
                detail.append(SOURCE_NAMES[idx]).append(": ").append(shortErr(e));
            }
        }
        throw new IOException(last == null ? "没有可用更新源" : detail.toString());
    }

    private static int[] sourceOrder(int preferred) {
        int n = SOURCE_BASES.length;
        int[] order = new int[n];
        int k = 0;
        order[k++] = preferred;
        for (int[] group : SOURCE_GROUPS) {
            for (int idx : group) {
                if (idx == preferred) continue;
                order[k++] = idx;
            }
        }
        return order;
    }

    private static ThreadFactory fetchThreadFactory() {
        final AtomicInteger seq = new AtomicInteger();
        return r -> {
            Thread t = new Thread(r, "jdook-fetch-" + seq.incrementAndGet());
            t.setDaemon(true);
            return t;
        };
    }

    // ------------------------------------------------------------------ app release

    static JSONObject latestRelease() throws Exception {
        Exception apiErr = null;
        for (int attempt = 0; attempt < 2; attempt++) {
            try {
                return new JSONObject(httpGetString(RELEASE_API, "application/vnd.github+json", 8000, 15000));
            } catch (Exception e) {
                apiErr = e;
                String m = String.valueOf(e.getMessage());
                if (m.contains("403") || m.contains("404")) break;
            }
        }
        try {
            JSONObject rel = latestReleaseViaWeb();
            if (rel != null) return rel;
        } catch (Exception ignored) {
        }
        throw apiErr != null ? apiErr : new IOException("无法检查新版本");
    }

    /**
     * Fallback when api.github.com is rate limited or blocked: resolve the latest tag from
     * github.com/releases/latest redirect and find the apk asset on the expanded assets page.
     */
    private static JSONObject latestReleaseViaWeb() throws Exception {
        String finalUrl = finalRedirectUrl(RELEASE_WEB, 8000, 15000);
        int idx = finalUrl.indexOf("/releases/tag/");
        if (idx < 0) return null;
        String tag = finalUrl.substring(idx + "/releases/tag/".length());
        int cut = tag.indexOf('?');
        if (cut >= 0) tag = tag.substring(0, cut);
        cut = tag.indexOf('#');
        if (cut >= 0) tag = tag.substring(0, cut);
        tag = URLDecoder.decode(tag.trim(), "UTF-8");
        if (tag.isEmpty()) return null;

        String apkUrl = "";
        try {
            String html = httpGetString(
                    "https://github.com/" + OWNER + "/" + REPO + "/releases/expanded_assets/" + tag,
                    null, 8000, 15000);
            Matcher m = Pattern.compile("href=\"([^\"]*/releases/download/[^\"]+\\.apk)\"").matcher(html);
            String fallback = "";
            while (m.find()) {
                String href = m.group(1);
                String full = href.startsWith("http") ? href : "https://github.com" + href;
                String lower = full.toLowerCase();
                if (lower.contains("release") || lower.contains("jdook")) {
                    apkUrl = full;
                    break;
                }
                if (fallback.isEmpty()) fallback = full;
            }
            if (apkUrl.isEmpty()) apkUrl = fallback;
        } catch (Exception ignored) {
        }
        if (apkUrl.isEmpty()) {
            apkUrl = "https://github.com/" + OWNER + "/" + REPO + "/releases/download/" + tag + "/app-release.apk";
        }
        JSONObject rel = new JSONObject();
        rel.put("tag_name", "v" + tag.replaceFirst("^[vV]", ""));
        rel.put("body", "");
        JSONArray assets = new JSONArray();
        JSONObject a = new JSONObject();
        a.put("name", "app-release.apk");
        a.put("browser_download_url", apkUrl);
        assets.put(a);
        rel.put("assets", assets);
        return rel;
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

        List<String> candidates = apkCandidates(url);
        if (candidates.isEmpty()) throw new IOException("下载地址为空");
        StringBuilder detail = new StringBuilder();
        Exception last = null;
        for (String candidate : candidates) {
            try {
                downloadToFile(candidate, dst, 256 * 1024 * 1024);
                if (!looksLikeApk(dst)) {
                    //noinspection ResultOfMethodCallIgnored
                    dst.delete();
                    last = new IOException("下载内容不是有效 APK");
                } else {
                    return dst.getAbsolutePath();
                }
            } catch (Exception e) {
                last = e;
            }
            if (detail.length() > 0) detail.append("；");
            detail.append(hostOf(candidate)).append(": ").append(shortErr(last));
        }
        throw new IOException("所有下载地址均失败（" + detail + "）");
    }

    private static List<String> apkCandidates(String url) {
        List<String> out = new ArrayList<>();
        if (url == null || url.isEmpty()) return out;
        out.add(url);
        if (url.startsWith("https://")) {
            for (String prefix : APK_MIRROR_PREFIXES) {
                out.add(prefix + url);
            }
        }
        return out;
    }

    private static void downloadToFile(String url, File dst, int maxBytes) throws IOException {
        File parent = dst.getParentFile();
        if (parent != null && !parent.exists()) {
            //noinspection ResultOfMethodCallIgnored
            parent.mkdirs();
        }
        File part = new File(parent, dst.getName() + ".part");
        //noinspection ResultOfMethodCallIgnored
        if (part.exists()) part.delete();
        try {
            try (InputStream in = openStream(url, null, 12000, 60000);
                 FileOutputStream out = new FileOutputStream(part)) {
                byte[] buf = new byte[65536];
                long total = 0;
                int n;
                while ((n = in.read(buf)) > 0) {
                    total += n;
                    if (total > maxBytes) throw new IOException("文件过大");
                    out.write(buf, 0, n);
                }
                out.flush();
                out.getFD().sync();
            }
            if (dst.exists() && !dst.delete()) throw new IOException("无法覆盖 " + dst.getName());
            if (!part.renameTo(dst)) throw new IOException("无法写入 " + dst.getName());
        } catch (IOException | RuntimeException e) {
            //noinspection ResultOfMethodCallIgnored
            part.delete();
            throw e;
        }
    }

    private static boolean looksLikeApk(File f) {
        if (!f.isFile() || f.length() < 1024) return false;
        try (FileInputStream in = new FileInputStream(f)) {
            int a = in.read();
            int b = in.read();
            return a == 'P' && b == 'K';
        } catch (Exception e) {
            return false;
        }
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

    /** Numeric version comparison, returns -1 / 0 / 1; leading v is ignored. */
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

    private static String shortErr(Exception e) {
        if (e == null) return "未知错误";
        if (e instanceof UnknownHostException) return "域名解析失败";
        if (e instanceof ConnectException) return "连接失败";
        String m = e.getMessage();
        if (m == null || m.isEmpty()) return e.getClass().getSimpleName();
        String lower = m.toLowerCase();
        if (lower.contains("timed out") || lower.contains("timeout")) return "超时";
        return m;
    }

    private static String hostOf(String url) {
        try {
            String h = new URL(url).getHost();
            return h == null || h.isEmpty() ? "下载源" : h;
        } catch (Exception e) {
            return "下载源";
        }
    }

    private static String finalRedirectUrl(String url, int connectMs, int readMs) throws IOException {
        URL u = new URL(url);
        for (int hop = 0; hop < 5; hop++) {
            HttpURLConnection conn = (HttpURLConnection) u.openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(connectMs);
            conn.setReadTimeout(readMs);
            conn.setRequestProperty("User-Agent", UA);
            int code = conn.getResponseCode();
            String loc = conn.getHeaderField("Location");
            conn.disconnect();
            if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                if (loc == null) throw new IOException("HTTP " + code + " 无跳转地址");
                u = new URL(u, loc);
                continue;
            }
            if (code < 200 || code >= 300) throw new IOException("HTTP " + code);
            return u.toString();
        }
        throw new IOException("跳转次数过多");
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

    private static String httpGetString(String url, String accept, int connectMs, int readMs) throws Exception {
        try (InputStream in = openStream(url, accept, connectMs, readMs)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static byte[] httpGetBytes(String url, int maxBytes, int connectMs, int readMs) throws Exception {
        try (InputStream in = openStream(url, null, connectMs, readMs)) {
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
