package com.jdook.local;

import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.widget.Toast;

import androidx.activity.ComponentActivity;

import com.chaquo.python.Python;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends ComponentActivity implements AppHost {
    private static final String TAG = "JdookLocal";
    private static final int REQ_LOGIN = 1001;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private AppState state;

    private int currentTab = 0;
    private boolean concurrentAccounts = true;

    private boolean logAutoScroll = true;
    private final StringBuilder logBuf = new StringBuilder();
    private final StringBuilder pendingLog = new StringBuilder();
    private boolean logFlushPosted = false;
    private volatile boolean uiVisible = true;
    private boolean logDirty = false;
    private static final int LOG_MAX_CHARS = 60000;
    private static final int LOG_KEEP_CHARS = 45000;

    private String earningsPin = "";
    private final List<String> accountPins = new ArrayList<>();

    private volatile boolean running = false;
    private volatile boolean backendReady = false;
    private volatile boolean updating = false;
    private String pendingApk = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("jdook", MODE_PRIVATE);
        logAutoScroll = prefs.getBoolean("log_auto_scroll", true);
        earningsPin = prefs.getString("earnings_pin", "");
        concurrentAccounts = prefs.getBoolean("concurrent_accounts", true);
        XposedManager.init(this);
        WebEngine.init(this);
        state = new AppState();
        state.setLogAutoScroll(logAutoScroll);
        state.setConcurrentAccounts(concurrentAccounts);
        state.setThreads(getThreads());
        state.setEarningsPin(earningsPin);
        state.setAutoSync(XposedManager.getAutoSync(this));
        AppUiKt.setAppContent(this, state, this);
        startBackend();
    }

    @Override
    protected void onResume() {
        super.onResume();
        uiVisible = true;
        GuardService.start(this);
        WebEngine.init(this);
        XposedManager.init(this);
        XposedManager.setChangeListener(() -> ui.post(this::refreshModuleStatus));
        refreshModuleStatus();
        state.setAutoSync(XposedManager.getAutoSync(this));
        if (backendReady) refreshAccounts();
        if (pendingApk != null && Updater.canInstall(this)) {
            final String path = pendingApk;
            pendingApk = null;
            ui.postDelayed(() -> installDownloaded(path), 400);
        }
        if (currentTab == 1 && logDirty) renderLog();
    }

    @Override
    protected void onPause() {
        super.onPause();
        uiVisible = false;
    }

    private void refreshModuleStatus() {
        state.setModuleActive(XposedManager.isActive());
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_LOGIN && resultCode == RESULT_OK && data != null) {
            String cookie = data.getStringExtra("cookie");
            String wg = data.getStringExtra("wg_token");
            if (cookie != null && !cookie.trim().isEmpty()) {
                String extras = "";
                if (wg != null && !wg.trim().isEmpty()) {
                    try {
                        JSONObject ex = new JSONObject();
                        ex.put("wg_token", wg.trim());
                        extras = ex.toString();
                    } catch (Throwable ignored) {
                    }
                }
                handleCookie(cookie, "网页登录", extras);
            }
        }
    }

    private void switchTab(int idx) {
        currentTab = idx;
        state.setTab(idx);
        if (idx == 1 && logDirty) renderLog();
        if (idx == 3) {
            loadEarnings();
            refreshAccounts();
        }
        if (idx == 2) refreshAccounts();
    }

    private void setStatus(String text) {
        state.setStatus(text);
    }

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }

    // ------------------------------------------------------------------ backend startup

    private void startBackend() {
        new Thread(() -> {
            try {
                String out = Backend.ensure(getApplicationContext());
                String scriptsDir = new File(getFilesDir(), "jdook").getAbsolutePath();
                ui.post(() -> {
                    backendReady = true;
                    loadTasks();
                    refreshAccounts();
                    setStatus("就绪");
                    appendLog("环境就绪：" + out);
                    appendLog("脚本目录：" + scriptsDir);
                    autoCloudUpdate();
                });
            } catch (Throwable t) {
                Log.e(TAG, "backend failed", t);
                ui.post(() -> {
                    setStatus("初始化失败");
                    appendLog("初始化失败：" + Log.getStackTraceString(t));
                    toast("初始化失败: " + t.getMessage());
                });
            }
        }, "jdook-backend").start();
    }

    // ------------------------------------------------------------------ tasks

    private void loadTasks() {
        try {
            String text = Backend.readTextFile(new File(getFilesDir(), "tasks.json"));
            state.setTasksJson(text, prefs.getString("selected", ""));
        } catch (Throwable t) {
            Log.e(TAG, "load tasks failed", t);
            appendLog("读取任务列表失败: " + t);
        }
    }

    private void startRun() {
        if (!backendReady) {
            toast("还在初始化，请稍等");
            return;
        }
        if (running) return;
        List<String> files = state.getSelectedFiles();
        if (files.isEmpty()) {
            toast("先勾选要执行的任务");
            return;
        }
        prefs.edit().putString("selected", state.selectedCsv()).apply();
        startRunFiles(files);
    }

    private void startOneClick() {
        if (!backendReady) {
            toast("还在初始化，请稍等");
            return;
        }
        if (running) return;
        List<String> files = state.getBeanFiles();
        state.selectOnly(files);
        prefs.edit().putString("selected", state.selectedCsv()).apply();
        if (files.isEmpty()) {
            toast("没有可执行的京豆任务");
            return;
        }
        startRunFiles(files);
    }

    private int getThreads() {
        int n = prefs.getInt("threads", 1);
        return Math.max(1, Math.min(9, n));
    }

    private void startRunFiles(List<String> files) {
        final int threads = getThreads();
        final boolean conc = concurrentAccounts;
        running = true;
        state.setRunning(true);
        state.setStopping(false);
        if (conc) {
            state.setProgress("正在执行…（共 " + files.size() + " 个任务，并发所有账号，任务线程 " + threads + "）");
        } else {
            state.setProgress("正在执行…（共 " + files.size() + " 个任务，线程 " + threads + "）");
        }
        switchTab(1);
        appendLog("----------------------------------------");
        if (conc) {
            appendLog("准备执行 " + files.size() + " 个任务：并发所有账号（任务线程 " + threads + "）");
        } else {
            appendLog("准备执行 " + files.size() + " 个任务（线程 " + threads + "）");
        }
        final String filesJson = new JSONArray(files).toString();
        new Thread(() -> {
            String summary = "";
            try {
                summary = Python.getInstance().getModule("runner")
                        .callAttr("run_tasks", filesJson, new UiBridge(), threads, conc).toString();
            } catch (Throwable t) {
                summary = "{\"ok\":false,\"message\":\"" + String.valueOf(t.getMessage()).replace("\"", "'") + "\"}";
                appendLog("运行失败: " + Log.getStackTraceString(t));
            }
            final String result = summary;
            ui.post(() -> {
                running = false;
                state.setRunning(false);
                state.setStopping(false);
                try {
                    JSONObject o = new JSONObject(result);
                    if (!o.optBoolean("ok", false)) {
                        String msg = o.optString("message", "执行失败");
                        state.setProgress(msg);
                        setStatus(msg);
                        appendLog("执行失败: " + msg);
                    } else {
                        int done = o.optInt("done", 0);
                        int failed = o.optInt("failed", 0);
                        boolean stopped = o.optBoolean("stopped", false);
                        String msg = (stopped ? "已停止" : "执行完成") + "：成功 " + done + " / 失败 " + failed;
                        state.setProgress(msg);
                        setStatus(msg);
                        appendLog(msg);
                    }
                } catch (Throwable t) {
                    state.setProgress("执行结束");
                    setStatus("就绪");
                }
                refreshAccounts();
            });
        }, "jdook-run").start();
    }

    private void requestStop() {
        if (!running) return;
        state.setStopping(true);
        state.setProgress("正在停止…");
        setStatus("正在停止");
        new Thread(() -> {
            try {
                Python.getInstance().getModule("runner").callAttr("stop");
            } catch (Throwable ignored) {
            }
        }, "jdook-stop").start();
    }

    public class UiBridge {
        public void onLine(String line) {
            appendLog(line);
        }

        public void onTaskStart(String file, String name) {
            ui.post(() -> {
                setStatus("正在执行: " + name);
                state.setProgress("正在执行: " + name + " (" + file + ")");
            });
        }

        public void onTaskEnd(String file, String status, String detail) {
            ui.post(() -> {
                if (!running) setStatus("就绪");
            });
        }
    }

    // ------------------------------------------------------------------ cloud update

    private static String shortMsg(Throwable t) {
        if (t == null) return "未知错误";
        String m = t.getMessage();
        return (m == null || m.isEmpty()) ? t.getClass().getSimpleName() : m;
    }

    /** 启动后静默同步脚本；每天最多自动查一次新版本。 */
    private void autoCloudUpdate() {
        new Thread(() -> {
            String scriptMsg = null;
            boolean changed = false;
            try {
                scriptMsg = Updater.updateScripts(MainActivity.this);
                changed = !scriptMsg.startsWith("脚本已是最新");
            } catch (Throwable ignored) {
            }
            final String fMsg = scriptMsg;
            final boolean fChanged = changed;
            if (fMsg != null && (fChanged || fMsg.contains("失败"))) {
                ui.post(() -> {
                    appendLog(fMsg);
                    if (fChanged) loadTasks();
                });
            }
            long last = prefs.getLong("last_update_check", 0L);
            if (System.currentTimeMillis() - last < 24L * 3600L * 1000L) return;
            try {
                JSONObject rel = Updater.latestRelease();
                String tag = Updater.releaseTag(rel);
                String url = Updater.pickApkUrl(rel);
                String cur = Updater.currentVersionName(MainActivity.this);
                prefs.edit().putLong("last_update_check", System.currentTimeMillis()).apply();
                if (tag.isEmpty() || url.isEmpty()) return;
                if (Updater.compareVersion(tag, cur) > 0) {
                    final String fTag = tag, fUrl = url, fNotes = Updater.releaseNotes(rel);
                    ui.post(() -> {
                        if (!isFinishing()) showUpdateDialog(fTag, fUrl, fNotes);
                    });
                }
            } catch (Throwable ignored) {
            }
        }, "jdook-cloud").start();
    }

    private void manualCheckUpdate() {
        if (!backendReady) {
            toast("还在初始化，请稍等");
            return;
        }
        if (running) {
            toast("任务运行中，先停止再检查更新");
            return;
        }
        if (updating) {
            toast("正在处理更新，请稍候");
            return;
        }
        updating = true;
        state.setUpdating(true);
        setStatus("正在检查更新…");
        appendLog("----------------------------------------");
        appendLog("正在检查脚本与版本更新…");
        new Thread(() -> {
            String scriptMsg;
            boolean scriptsChanged = false;
            try {
                scriptMsg = Updater.updateScripts(MainActivity.this);
                scriptsChanged = !scriptMsg.startsWith("脚本已是最新");
            } catch (Throwable t) {
                scriptMsg = "脚本云更新失败：" + shortMsg(t);
            }
            String appMsg;
            String tag = "";
            String url = "";
            String notes = "";
            boolean hasNew = false;
            try {
                JSONObject rel = Updater.latestRelease();
                tag = Updater.releaseTag(rel);
                url = Updater.pickApkUrl(rel);
                notes = Updater.releaseNotes(rel);
                String cur = Updater.currentVersionName(MainActivity.this);
                if (tag.isEmpty() || url.isEmpty()) {
                    appMsg = "没有找到可下载的 Release 安装包（当前 v" + cur + "）";
                } else if (Updater.compareVersion(tag, cur) > 0) {
                    hasNew = true;
                    appMsg = "发现新版本 " + tag + "（当前 v" + cur + "）";
                    prefs.edit().putLong("last_update_check", System.currentTimeMillis()).apply();
                } else {
                    appMsg = "当前已是最新版本 v" + cur;
                }
            } catch (Throwable t) {
                appMsg = "检查新版本失败：" + shortMsg(t);
            }
            final String fScript = scriptMsg;
            final String fApp = appMsg;
            final String fTag = tag;
            final String fUrl = url;
            final String fNotes = notes;
            final boolean fChanged = scriptsChanged;
            final boolean fNew = hasNew;
            ui.post(() -> {
                updating = false;
                state.setUpdating(false);
                appendLog(fScript);
                if (fChanged) loadTasks();
                appendLog(fApp);
                if (fNew) {
                    setStatus("发现新版本 " + fTag);
                    showUpdateDialog(fTag, fUrl, fNotes);
                } else {
                    toast(fScript + "；" + fApp);
                    if (!running) setStatus("就绪");
                }
            });
        }, "jdook-update").start();
    }

    private void showUpdateDialog(String tag, String url, String notes) {
        String body = notes == null ? "" : notes.trim();
        if (body.length() > 600) body = body.substring(0, 600) + "…";
        state.showUpdate(tag, url, body, Updater.currentVersionName(this));
    }

    private void startDownloadApk(String url, String tag) {
        if (updating) {
            toast("正在处理更新，请稍候");
            return;
        }
        updating = true;
        state.setUpdating(true);
        setStatus("正在下载新版本…");
        appendLog("开始下载新版本 " + tag + " …");
        new Thread(() -> {
            try {
                final String path = Updater.downloadApk(MainActivity.this, url, tag);
                ui.post(() -> {
                    updating = false;
                    state.setUpdating(false);
                    appendLog("新版本下载完成：" + path);
                    setStatus("下载完成");
                    installDownloaded(path);
                });
            } catch (Throwable t) {
                final String m = "下载新版本失败：" + shortMsg(t);
                ui.post(() -> {
                    updating = false;
                    state.setUpdating(false);
                    appendLog(m);
                    toast(m);
                    if (!running) setStatus("就绪");
                });
            }
        }, "jdook-download").start();
    }

    private void installDownloaded(String path) {
        if (path == null || !new File(path).isFile()) return;
        if (!Updater.canInstall(this)) {
            pendingApk = path;
            toast("请允许 JDOOK 安装未知应用");
            appendLog("需要允许「安装未知应用」：在系统设置里打开开关后返回本页会自动继续安装");
            Updater.openInstallPermission(this);
            return;
        }
        try {
            Updater.installApk(this, path);
            appendLog("已调起系统安装界面，按提示完成安装");
            setStatus("等待安装");
        } catch (Throwable t) {
            appendLog("调起安装失败：" + shortMsg(t));
            toast("调起安装失败");
        }
    }

    // ------------------------------------------------------------------ logging

    private void appendLog(String line) {
        if (line == null) return;
        boolean schedule = false;
        synchronized (pendingLog) {
            pendingLog.append(line).append('\n');
            if (!logFlushPosted) {
                logFlushPosted = true;
                schedule = true;
            }
        }
        if (schedule) ui.postDelayed(this::flushLog, 150);
    }

    private void flushLog() {
        String chunk;
        synchronized (pendingLog) {
            logFlushPosted = false;
            chunk = pendingLog.toString();
            pendingLog.setLength(0);
        }
        if (chunk.isEmpty()) return;
        logBuf.append(chunk);
        if (logBuf.length() > LOG_MAX_CHARS) {
            int cut = logBuf.length() - LOG_KEEP_CHARS;
            logBuf.delete(0, cut);
        }
        logDirty = true;
        if (uiVisible && currentTab == 1) renderLog();
    }

    private void renderLog() {
        logDirty = false;
        state.setLogText(logBuf.toString());
    }

    // ------------------------------------------------------------------ accounts

    private void handleCookie(String cookie, String source) {
        handleCookie(cookie, source, "");
    }

    private void handleCookie(String cookie, String source, String extrasJson) {
        setStatus("正在生成设备资料…");
        appendLog("[" + source + "] 开始导入账号…");
        final String extras = extrasJson == null ? "" : extrasJson;
        new Thread(() -> {
            String res;
            try {
                res = Python.getInstance().getModule("runner").callAttr("add_account", cookie, extras).toString();
            } catch (Throwable t) {
                res = "{\"ok\":false,\"message\":\"添加失败: " + String.valueOf(t.getMessage()).replace("\"", "'") + "\"}";
            }
            final String out = res;
            ui.post(() -> {
                try {
                    JSONObject o = new JSONObject(out);
                    JSONArray arr = o.optJSONArray("results");
                    if (arr != null && arr.length() > 0) {
                        int added = 0;
                        int updated = 0;
                        int okCount = 0;
                        for (int i = 0; i < arr.length(); i++) {
                            JSONObject r = arr.getJSONObject(i);
                            appendLog("[账号] " + r.optString("pin") + "：" + r.optString("message"));
                            if (r.optBoolean("ok", false)) okCount++;
                            if (r.optBoolean("added", false)) added++;
                            else updated++;
                        }
                        StringBuilder t = new StringBuilder();
                        if (added > 0) t.append("已添加 ").append(added).append(" 个新账号");
                        if (updated > 0) {
                            if (t.length() > 0) t.append("，");
                            t.append("已更新 ").append(updated).append(" 个现有账号");
                        }
                        if (okCount < arr.length()) {
                            t.append("（部分设备令牌获取失败，可稍后点刷新资料）");
                        }
                        toast(t.toString());
                    } else {
                        String msg = o.optString("message", "添加失败");
                        appendLog("[账号] " + msg);
                        toast(msg);
                    }
                } catch (Throwable t) {
                    appendLog("[账号] 返回异常: " + out);
                    toast("导入返回异常");
                }
                setStatus("就绪");
                refreshAccounts();
            });
        }, "jdook-account").start();
    }

    private void refreshProfiles() {
        if (!backendReady) return;
        setStatus("正在刷新设备令牌…");
        new Thread(() -> {
            String res;
            try {
                res = Python.getInstance().getModule("runner").callAttr("refresh_profiles").toString();
            } catch (Throwable t) {
                res = "{\"ok\":false,\"results\":[]}";
            }
            final String out = res;
            ui.post(() -> {
                try {
                    JSONObject o = new JSONObject(out);
                    JSONArray arr = o.optJSONArray("results");
                    int ok = 0;
                    if (arr != null) {
                        for (int i = 0; i < arr.length(); i++) {
                            JSONObject r = arr.getJSONObject(i);
                            appendLog("[刷新] " + r.optString("pin") + "：" + r.optString("message"));
                            if (r.optBoolean("ok", false)) ok++;
                        }
                        toast("刷新完成：" + ok + "/" + arr.length());
                    }
                } catch (Throwable ignored) {
                }
                setStatus("就绪");
                refreshAccounts();
            });
        }, "jdook-refresh").start();
    }

    private void refreshAccounts() {
        if (!backendReady) return;
        new Thread(() -> {
            String res;
            try {
                res = Python.getInstance().getModule("runner").callAttr("list_accounts").toString();
            } catch (Throwable t) {
                res = "[]";
            }
            final String out = res;
            ui.post(() -> renderAccounts(out));
        }, "jdook-accounts").start();
    }

    private void renderAccounts(String json) {
        JSONArray arr;
        try {
            arr = new JSONArray(json);
        } catch (Throwable t) {
            arr = new JSONArray();
        }
        accountPins.clear();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            String pin = o.optString("pin");
            if (!pin.isEmpty()) accountPins.add(pin);
        }
        boolean pinDropped = false;
        if (!earningsPin.isEmpty() && !accountPins.contains(earningsPin)) {
            earningsPin = "";
            prefs.edit().putString("earnings_pin", "").apply();
            pinDropped = true;
        }
        state.setEarningsPin(earningsPin);
        state.setAccountsJson(json);
        if (pinDropped && currentTab == 3) loadEarnings();
    }

    // ------------------------------------------------------------------ earnings

    private void loadEarnings() {
        if (!backendReady) return;
        final String pin = earningsPin;
        state.setEarningsText("读取中…");
        new Thread(() -> {
            String text;
            try {
                text = Python.getInstance().getModule("runner").callAttr("earnings_text", pin).toString();
            } catch (Throwable t) {
                text = "读取失败: " + t;
            }
            final String out = text;
            ui.post(() -> {
                if (!pin.equals(earningsPin)) return;
                state.setEarningsText(out);
            });
        }, "jdook-earnings").start();
    }

    // ------------------------------------------------------------------ AppHost

    @Override
    public void onTabSelected(int index) {
        switchTab(index);
    }

    @Override
    public void onThreadsChanged(int threads) {
        int n = Math.max(1, Math.min(9, threads));
        prefs.edit().putInt("threads", n).apply();
        state.setThreads(n);
    }

    @Override
    public void onConcurrentChanged(boolean value) {
        concurrentAccounts = value;
        prefs.edit().putBoolean("concurrent_accounts", value).apply();
        state.setConcurrentAccounts(value);
    }

    @Override
    public void onLogAutoScrollChanged(boolean value) {
        logAutoScroll = value;
        prefs.edit().putBoolean("log_auto_scroll", value).apply();
        state.setLogAutoScroll(value);
    }

    @Override
    public void onClearLog() {
        synchronized (pendingLog) {
            pendingLog.setLength(0);
        }
        logBuf.setLength(0);
        logDirty = false;
        state.setLogText("");
    }

    @Override
    public void onStartRun() {
        startRun();
    }

    @Override
    public void onOneClick() {
        startOneClick();
    }

    @Override
    public void onStopRun() {
        requestStop();
    }

    @Override
    protected void onStop() {
        super.onStop();
    }

    @Override
    public void onCheckUpdate() {
        manualCheckUpdate();
    }

    @Override
    public void onWebLogin() {
        startActivityForResult(new Intent(this, LoginActivity.class), REQ_LOGIN);
    }

    @Override
    public void onPasteCookie(String text) {
        state.setPasteDialog(false);
        handleCookie(text, "粘贴 Cookie");
    }

    @Override
    public void onRefreshProfiles() {
        refreshProfiles();
    }

    @Override
    public void onAutoSyncChanged(boolean value) {
        XposedManager.setAutoSync(this, value);
        state.setAutoSync(value);
    }

    @Override
    public void onDeleteAccount(String pin) {
        new Thread(() -> {
            try {
                Python.getInstance().getModule("runner").callAttr("delete_account", pin);
            } catch (Throwable ignored) {
            }
            ui.post(this::refreshAccounts);
        }, "jdook-delete").start();
    }

    @Override
    public void onShowParams(String pin) {
        state.showParamsLoading(pin);
        new Thread(() -> {
            String out;
            try {
                out = Python.getInstance().getModule("runner").callAttr("account_params", pin).toString();
            } catch (Throwable t) {
                try {
                    JSONObject err = new JSONObject();
                    err.put("ok", false);
                    err.put("pin", pin);
                    err.put("message", "读取参数失败：" + shortMsg(t));
                    out = err.toString();
                } catch (Throwable ignored) {
                    out = "{\"ok\":false,\"message\":\"读取参数失败\"}";
                }
            }
            final String res = out;
            ui.post(() -> state.setParamsJson(res));
        }, "jdook-params").start();
    }

    @Override
    public void onRefreshEarnings() {
        loadEarnings();
    }

    @Override
    public void onEarningsPinSelected(String pin) {
        earningsPin = pin == null ? "" : pin;
        prefs.edit().putString("earnings_pin", earningsPin).apply();
        state.setEarningsPin(earningsPin);
        loadEarnings();
    }

    @Override
    public void onSelectionChanged(String csv) {
        prefs.edit().putString("selected", csv == null ? "" : csv).apply();
    }

    @Override
    public void onDownloadUpdate(String tag, String url) {
        state.setUpdateDialog(null);
        startDownloadApk(url, tag);
    }

    @Override
    public void onDismissUpdate() {
        state.setUpdateDialog(null);
    }

    @Override
    public void onDismissParams() {
        state.clearParams();
    }
}
