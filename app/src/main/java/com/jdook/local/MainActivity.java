package com.jdook.local;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {
    private static final String TAG = "JdookLocal";
    private static final int REQ_LOGIN = 1001;
    private static final int BG = 0xFFF3F4F6;
    private static final int CARD = 0xFFFFFFFF;
    private static final int TEXT = 0xFF1B1B1B;
    private static final int SUB = 0xFF777777;
    private static final int ACCENT = 0xFFD81E06;
    private static final int TAB_ON = 0xFFFFFFFF;
    private static final int TAB_OFF = 0xFFE3E5E8;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;

    private TextView statusView;
    private Button[] tabBtns = new Button[4];
    private View[] panels = new View[4];
    private int currentTab = 0;

    private LinearLayout taskListLayout;
    private final List<String> taskFiles = new ArrayList<>();
    private final List<String> taskNames = new ArrayList<>();
    private final List<CheckBox> taskBoxes = new ArrayList<>();
    /** true = 京豆任务, false = 统计任务（只读统计，不发京豆）。 */
    private final List<Boolean> taskIsBean = new ArrayList<>();
    private TextView taskSummary;
    private Button runBtn;
    private Button oneClickBtn;
    private TextView threadsLabel;
    private SeekBar threadsBar;
    private CheckBox concurrentAccountsBox;
    private boolean concurrentAccounts = true;
    private Button stopBtn;
    private TextView progressView;

    private ScrollView logScroll;
    private TextView logView;
    private CheckBox logAutoScrollBox;
    private boolean logAutoScroll = true;
    private final StringBuilder logBuf = new StringBuilder();
    private final StringBuilder pendingLog = new StringBuilder();
    private boolean logFlushPosted = false;
    private volatile boolean uiVisible = true;
    private boolean logDirty = false;
    private static final int LOG_MAX_CHARS = 60000;
    private static final int LOG_KEEP_CHARS = 45000;

    private LinearLayout accountsListLayout;
    private TextView accountsHint;
    private TextView moduleStatus;
    private CheckBox autoSyncBox;
    private final List<String> accountPins = new ArrayList<>();

    private ScrollView earningsScroll;
    private TextView earningsView;
    private Button earningsPickerBtn;
    private String earningsPin = "";

    private volatile boolean running = false;
    private volatile boolean backendReady = false;
    private Button checkUpdateBtn;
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
        buildUi();
        startBackend();
    }

    @Override
    protected void onResume() {
        super.onResume();
        uiVisible = true;
        WebEngine.init(this);
        XposedManager.init(this);
        XposedManager.setChangeListener(() -> ui.post(this::refreshModuleStatus));
        refreshModuleStatus();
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
        if (moduleStatus == null) return;
        boolean active = XposedManager.isActive();
        if (active) {
            moduleStatus.setText("LSPosed 模块：已激活（在京东 App 里打开一下即可自动同步登录态与 wg-sdk-token）");
            moduleStatus.setTextColor(0xFF1B7F3B);
        } else {
            moduleStatus.setText("LSPosed 模块：未激活（可用下方网页登录或粘贴 Cookie；激活后自动同步）");
            moduleStatus.setTextColor(SUB);
        }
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

    // ------------------------------------------------------------------ UI build

    private int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private GradientDrawable roundBg(int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radiusDp));
        return d;
    }

    private Button makeButton(String text, boolean primary) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setTextColor(primary ? Color.WHITE : TEXT);
        b.setBackground(roundBg(primary ? ACCENT : 0xFFE8EAED, 8));
        b.setPadding(dp(14), dp(6), dp(14), dp(6));
        b.setMinimumHeight(dp(40));
        b.setStateListAnimator(null);
        return b;
    }

    private LinearLayout row() {
        LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        r.setGravity(Gravity.CENTER_VERTICAL);
        return r;
    }

    private LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    private LinearLayout.LayoutParams weightLp(float weight) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, weight);
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);

        // header
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.VERTICAL);
        header.setPadding(dp(14), dp(10), dp(14), dp(4));
        LinearLayout titleRow = row();
        TextView title = new TextView(this);
        title.setText("JDOOK 本地任务");
        title.setTextSize(18);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(TEXT);
        titleRow.addView(title, weightLp(1));
        checkUpdateBtn = new Button(this);
        checkUpdateBtn.setText("检查更新");
        checkUpdateBtn.setAllCaps(false);
        checkUpdateBtn.setTextSize(13);
        checkUpdateBtn.setTypeface(Typeface.DEFAULT_BOLD);
        checkUpdateBtn.setTextColor(ACCENT);
        GradientDrawable updateBg = new GradientDrawable();
        updateBg.setColor(0xFFFFFFFF);
        updateBg.setCornerRadius(dp(17));
        updateBg.setStroke(dp(1), ACCENT);
        checkUpdateBtn.setBackground(updateBg);
        checkUpdateBtn.setPadding(dp(16), 0, dp(16), 0);
        checkUpdateBtn.setMinHeight(dp(34));
        checkUpdateBtn.setMinimumWidth(dp(84));
        checkUpdateBtn.setMinWidth(dp(84));
        checkUpdateBtn.setGravity(Gravity.CENTER);
        checkUpdateBtn.setStateListAnimator(null);
        checkUpdateBtn.setOnClickListener(v -> manualCheckUpdate());
        titleRow.addView(checkUpdateBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        header.addView(titleRow);
        statusView = new TextView(this);
        statusView.setText("初始化中…");
        statusView.setTextSize(12);
        statusView.setTextColor(SUB);
        statusView.setPadding(0, dp(2), 0, 0);
        header.addView(statusView);
        root.addView(header);

        // tabs
        LinearLayout tabs = row();
        tabs.setPadding(dp(10), 0, dp(10), dp(6));
        String[] tabNames = {"任务", "日志", "账号", "收益"};
        for (int i = 0; i < 4; i++) {
            final int idx = i;
            Button b = new Button(this);
            b.setText(tabNames[i]);
            b.setAllCaps(false);
            b.setTextSize(14);
            b.setStateListAnimator(null);
            b.setTextColor(TEXT);
            b.setBackground(roundBg(TAB_OFF, 8));
            b.setOnClickListener(v -> switchTab(idx));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(38), 1);
            p.setMargins(dp(3), 0, dp(3), 0);
            tabs.addView(b, p);
            tabBtns[i] = b;
        }
        root.addView(tabs);

        FrameLayout content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        // ---------- tasks panel ----------
        LinearLayout tasksPanel = new LinearLayout(this);
        tasksPanel.setOrientation(LinearLayout.VERTICAL);
        tasksPanel.setPadding(dp(10), 0, dp(10), dp(8));
        LinearLayout taskHead = row();
        Button allBtn = makeButton("全选京豆", false);
        Button noneBtn = makeButton("全不选", false);
        allBtn.setOnClickListener(v -> selectAllBeanTasks());
        noneBtn.setOnClickListener(v -> setAllTasks(false));
        taskHead.addView(allBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams gap = lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        gap.leftMargin = dp(6);
        taskHead.addView(noneBtn, gap);
        taskSummary = new TextView(this);
        taskSummary.setText("0/0");
        taskSummary.setTextColor(SUB);
        taskSummary.setTextSize(13);
        taskSummary.setGravity(Gravity.END);
        taskHead.addView(taskSummary, weightLp(1));
        tasksPanel.addView(taskHead);

        oneClickBtn = makeButton("一键完成（直接运行全部京豆任务）", true);
        oneClickBtn.setOnClickListener(v -> startOneClick());
        LinearLayout.LayoutParams ocp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ocp.topMargin = dp(6);
        tasksPanel.addView(oneClickBtn, ocp);

        LinearLayout threadRow = row();
        threadRow.setGravity(Gravity.CENTER_VERTICAL);
        threadRow.setPadding(0, dp(8), 0, 0);
        threadsLabel = new TextView(this);
        threadsLabel.setTextSize(13);
        threadsLabel.setTextColor(TEXT);
        threadRow.addView(threadsLabel);
        threadsBar = new SeekBar(this);
        threadsBar.setMax(8); // 1-9
        final int savedThreads = getThreads();
        threadsBar.setProgress(savedThreads - 1);
        threadsLabel.setText("线程数：" + savedThreads);
        threadsBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar seekBar, int progress, boolean fromUser) {
                int n = progress + 1;
                threadsLabel.setText("线程数：" + n);
                prefs.edit().putInt("threads", n).apply();
            }

            @Override
            public void onStartTrackingTouch(SeekBar seekBar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar seekBar) {
            }
        });
        LinearLayout.LayoutParams tbp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        tbp.leftMargin = dp(10);
        threadRow.addView(threadsBar, tbp);
        tasksPanel.addView(threadRow);

        concurrentAccountsBox = new CheckBox(this);
        concurrentAccountsBox.setText("并发所有账号（每个任务内所有账号同时执行）");
        concurrentAccountsBox.setTextSize(13);
        concurrentAccountsBox.setTextColor(TEXT);
        concurrentAccountsBox.setPadding(0, dp(2), 0, 0);
        concurrentAccountsBox.setChecked(concurrentAccounts);
        concurrentAccountsBox.setOnCheckedChangeListener((buttonView, isChecked) -> {
            concurrentAccounts = isChecked;
            prefs.edit().putBoolean("concurrent_accounts", isChecked).apply();
        });
        tasksPanel.addView(concurrentAccountsBox);

        ScrollView taskScroll = new ScrollView(this);
        taskListLayout = new LinearLayout(this);
        taskListLayout.setOrientation(LinearLayout.VERTICAL);
        taskListLayout.setBackground(roundBg(CARD, 10));
        taskListLayout.setPadding(dp(6), dp(4), dp(6), dp(4));
        taskScroll.addView(taskListLayout);
        LinearLayout.LayoutParams tl = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        tl.topMargin = dp(6);
        tasksPanel.addView(taskScroll, tl);

        LinearLayout runRow = row();
        runRow.setPadding(0, dp(8), 0, 0);
        runBtn = makeButton("开始执行", true);
        runBtn.setOnClickListener(v -> startRun());
        stopBtn = makeButton("停止", false);
        stopBtn.setEnabled(false);
        stopBtn.setOnClickListener(v -> requestStop());
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        runRow.addView(runBtn, rp);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        sp.leftMargin = dp(8);
        runRow.addView(stopBtn, sp);
        tasksPanel.addView(runRow);

        progressView = new TextView(this);
        progressView.setText("勾选任务后点「开始执行」；「一键完成」会直接跑完全部京豆任务（统计任务不参与）。线程数控制同时执行的任务数（1-9）。勾选「并发所有账号」时，每个任务内部的所有账号会各用一条线程同时执行。");
        progressView.setTextSize(12);
        progressView.setTextColor(SUB);
        progressView.setPadding(0, dp(6), 0, 0);
        tasksPanel.addView(progressView);
        panels[0] = tasksPanel;
        content.addView(tasksPanel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // ---------- log panel ----------
        LinearLayout logPanel = new LinearLayout(this);
        logPanel.setOrientation(LinearLayout.VERTICAL);
        logPanel.setPadding(dp(10), 0, dp(10), dp(8));
        LinearLayout logHead = row();
        Button clearLog = makeButton("清空日志", false);
        clearLog.setTextSize(12);
        clearLog.setPadding(dp(10), dp(4), dp(10), dp(4));
        clearLog.setMinimumWidth(0);
        clearLog.setMinWidth(0);
        clearLog.setOnClickListener(v -> {
            logBuf.setLength(0);
            logDirty = false;
            logView.setText("");
        });
        logHead.addView(clearLog);
        View logSpacer = new View(this);
        // 用固定高度 1px + weight 横向撑开；直接 WRAP_CONTENT 会在 AT_MOST 高度下被撑满整行
        logHead.addView(logSpacer, new LinearLayout.LayoutParams(0, 1, 1));
        Button topLog = makeButton("顶部", false);
        topLog.setTextSize(12);
        topLog.setPadding(dp(10), dp(4), dp(10), dp(4));
        topLog.setMinimumWidth(0);
        topLog.setMinWidth(0);
        topLog.setOnClickListener(v -> scrollLogToTop());
        logHead.addView(topLog, lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        Button bottomLog = makeButton("底部", false);
        bottomLog.setTextSize(12);
        bottomLog.setPadding(dp(10), dp(4), dp(10), dp(4));
        bottomLog.setMinimumWidth(0);
        bottomLog.setMinWidth(0);
        LinearLayout.LayoutParams blp = lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        blp.leftMargin = dp(4);
        bottomLog.setOnClickListener(v -> scrollLogToBottom());
        logHead.addView(bottomLog, blp);
        logAutoScrollBox = new CheckBox(this);
        logAutoScrollBox.setText("自动滚动");
        logAutoScrollBox.setTextSize(13);
        logAutoScrollBox.setTextColor(TEXT);
        logAutoScrollBox.setPadding(dp(4), 0, 0, 0);
        logAutoScrollBox.setChecked(logAutoScroll);
        logAutoScrollBox.setOnCheckedChangeListener((buttonView, isChecked) -> {
            logAutoScroll = isChecked;
            prefs.edit().putBoolean("log_auto_scroll", isChecked).apply();
            if (isChecked) {
                scrollLogToBottom();
            }
        });
        LinearLayout.LayoutParams wlp = lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        wlp.leftMargin = dp(4);
        logHead.addView(logAutoScrollBox, wlp);
        logPanel.addView(logHead);

        logScroll = new ScrollView(this);
        logScroll.setBackground(roundBg(CARD, 10));
        logScroll.setPadding(dp(6), dp(6), dp(6), dp(6));
        logView = new TextView(this);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextSize(11);
        logView.setTextColor(TEXT);
        logView.setPadding(dp(4), dp(4), dp(4), dp(4));
        logView.setTextIsSelectable(true);
        logScroll.addView(logView, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams llp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        llp.topMargin = dp(6);
        logPanel.addView(logScroll, llp);
        panels[1] = logPanel;
        content.addView(logPanel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // ---------- accounts panel ----------
        LinearLayout accountsPanel = new LinearLayout(this);
        accountsPanel.setOrientation(LinearLayout.VERTICAL);
        accountsPanel.setPadding(dp(10), 0, dp(10), dp(8));
        LinearLayout accHead = row();
        Button webLogin = makeButton("网页登录添加", true);
        webLogin.setOnClickListener(v -> startActivityForResult(new Intent(this, LoginActivity.class), REQ_LOGIN));
        Button pasteBtn = makeButton("粘贴 Cookie", false);
        pasteBtn.setOnClickListener(v -> showPasteDialog());
        Button refreshBtn = makeButton("刷新资料", false);
        refreshBtn.setOnClickListener(v -> refreshProfiles());
        LinearLayout.LayoutParams ap1 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.2f);
        accHead.addView(webLogin, ap1);
        LinearLayout.LayoutParams ap2 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        ap2.leftMargin = dp(6);
        accHead.addView(pasteBtn, ap2);
        LinearLayout.LayoutParams ap3 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        ap3.leftMargin = dp(6);
        accHead.addView(refreshBtn, ap3);
        accountsPanel.addView(accHead);

        moduleStatus = new TextView(this);
        moduleStatus.setTextSize(12);
        moduleStatus.setPadding(0, dp(6), 0, 0);
        accountsPanel.addView(moduleStatus);

        autoSyncBox = new CheckBox(this);
        autoSyncBox.setText("自动同步京东登录态（需 LSPosed 模块激活）");
        autoSyncBox.setTextSize(13);
        autoSyncBox.setTextColor(TEXT);
        autoSyncBox.setPadding(0, dp(2), 0, 0);
        autoSyncBox.setChecked(XposedManager.getAutoSync(this));
        autoSyncBox.setOnCheckedChangeListener((buttonView, isChecked) ->
                XposedManager.setAutoSync(MainActivity.this, isChecked));
        accountsPanel.addView(autoSyncBox);

        ScrollView accScroll = new ScrollView(this);
        accountsListLayout = new LinearLayout(this);
        accountsListLayout.setOrientation(LinearLayout.VERTICAL);
        accScroll.addView(accountsListLayout);
        LinearLayout.LayoutParams al = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        al.topMargin = dp(6);
        accountsPanel.addView(accScroll, al);

        accountsHint = new TextView(this);
        accountsHint.setTextSize(12);
        accountsHint.setTextColor(SUB);
        accountsHint.setPadding(0, dp(6), 0, 0);
        accountsHint.setText("登录只用于读取你的 pt_key / pt_pin，Cookie 只保存在本机。\n"
                + "设备信息与 x-api-eid-token 由内置 WebView 在本机生成，不上传任何服务器。\n"
                + "wg-sdk-token 由京东 App 的指纹 SDK 按设备生成（不区分账号）：LSPosed 模块从京东 App 同步一次后，本机会记住这份设备令牌，新增账号或刷新资料时会自动复用；完全没同步过时，需要它的玩法（weGame、天天刮京豆、金融、捕鱼等）运行时会自动跳过，打开一次京东 App 即可同步。");
        accountsPanel.addView(accountsHint);
        panels[2] = accountsPanel;
        content.addView(accountsPanel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // ---------- earnings panel ----------
        LinearLayout earningsPanel = new LinearLayout(this);
        earningsPanel.setOrientation(LinearLayout.VERTICAL);
        earningsPanel.setPadding(dp(10), 0, dp(10), dp(8));
        LinearLayout earnHead = row();
        earningsPickerBtn = makeButton("账号：全部账号 ▾", false);
        earningsPickerBtn.setTextSize(13);
        earningsPickerBtn.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
        earningsPickerBtn.setMaxLines(1);
        earningsPickerBtn.setEllipsize(TextUtils.TruncateAt.END);
        earningsPickerBtn.setOnClickListener(v -> showEarningsAccountPicker());
        LinearLayout.LayoutParams ep = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        earnHead.addView(earningsPickerBtn, ep);
        Button reloadEarn = makeButton("刷新收益", false);
        reloadEarn.setTextSize(13);
        reloadEarn.setOnClickListener(v -> loadEarnings());
        LinearLayout.LayoutParams rlp = lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rlp.leftMargin = dp(6);
        earnHead.addView(reloadEarn, rlp);
        earningsPanel.addView(earnHead);
        updateEarningsPickerLabel();

        TextView earnHint = new TextView(this);
        earnHint.setText("数据来自本机 cache/earnings；点左侧可切换查看单个账号");
        earnHint.setTextSize(12);
        earnHint.setTextColor(SUB);
        earnHint.setPadding(0, dp(4), 0, 0);
        earningsPanel.addView(earnHint);

        earningsScroll = new ScrollView(this);
        earningsView = new TextView(this);
        earningsView.setTypeface(Typeface.MONOSPACE);
        earningsView.setTextSize(11);
        earningsView.setTextColor(TEXT);
        earningsView.setBackground(roundBg(CARD, 10));
        earningsView.setPadding(dp(8), dp(8), dp(8), dp(8));
        earningsScroll.addView(earningsView);
        LinearLayout.LayoutParams el = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        el.topMargin = dp(6);
        earningsPanel.addView(earningsScroll, el);
        panels[3] = earningsPanel;
        content.addView(earningsPanel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        Ui.setEdgeToEdgeContent(this, root, BG);
        switchTab(0);
    }

    private void switchTab(int idx) {
        currentTab = idx;
        for (int i = 0; i < 4; i++) {
            panels[i].setVisibility(i == idx ? View.VISIBLE : View.GONE);
            tabBtns[i].setBackground(roundBg(i == idx ? TAB_ON : TAB_OFF, 8));
            tabBtns[i].setTypeface(i == idx ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
        }
        if (idx == 1 && logDirty) renderLog();
        if (idx == 3) {
            loadEarnings();
            refreshAccounts();
        }
        if (idx == 2) refreshAccounts();
    }

    private void setStatus(String text) {
        statusView.setText(text);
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

    private static String taskGroupOf(JSONObject o, String file) {
        String g = o.optString("group", "").trim().toLowerCase();
        if (g.isEmpty()) {
            if ("jd_yjwc.py".equals(file)) g = "oneclick";
            else if ("jd_beans_7days_new.py".equals(file) || "jd_sytj.py".equals(file)) g = "stats";
            else g = "bean";
        }
        return g;
    }

    private void loadTasks() {
        try {
            String text = Backend.readTextFile(new File(getFilesDir(), "tasks.json"));
            JSONArray arr = new JSONArray(text);
            taskFiles.clear();
            taskNames.clear();
            taskBoxes.clear();
            taskIsBean.clear();
            taskListLayout.removeAllViews();
            String selected = prefs.getString("selected", "");
            List<String> sel = new ArrayList<>();
            if (!selected.isEmpty()) {
                for (String s : selected.split(",")) if (!s.isEmpty()) sel.add(s);
            }
            List<JSONObject> beans = new ArrayList<>();
            List<JSONObject> stats = new ArrayList<>();
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.getJSONObject(i);
                String file = o.optString("file");
                if (file.isEmpty()) continue;
                String group = taskGroupOf(o, file);
                if ("oneclick".equals(group)) continue; // 一键完成由顶部按钮直接运行全部京豆任务
                if ("stats".equals(group)) stats.add(o);
                else beans.add(o);
            }
            addTaskGroup("京豆任务（" + beans.size() + "）", beans, sel, true);
            addTaskGroup("统计任务（" + stats.size() + "）", stats, sel, false);
            updateTaskSummary();
        } catch (Throwable t) {
            Log.e(TAG, "load tasks failed", t);
            appendLog("读取任务列表失败: " + t);
        }
    }

    private void addTaskGroup(String title, List<JSONObject> items, List<String> sel, boolean bean) {
        if (items.isEmpty()) return;
        TextView head = new TextView(this);
        head.setText(title);
        head.setTextSize(13);
        head.setTypeface(Typeface.DEFAULT_BOLD);
        head.setTextColor(SUB);
        head.setPadding(dp(6), dp(8), dp(6), dp(4));
        taskListLayout.addView(head);
        for (JSONObject o : items) {
            final String file = o.optString("file");
            final String name = o.optString("name");
            if (file.isEmpty()) continue;
            taskFiles.add(file);
            taskNames.add(name);
            taskIsBean.add(bean);
            CheckBox cb = new CheckBox(this);
            cb.setText(name + "   " + file.replace(".py", ""));
            cb.setTextSize(14);
            cb.setTextColor(TEXT);
            cb.setPadding(dp(4), dp(4), dp(4), dp(4));
            cb.setChecked(sel.contains(file));
            cb.setOnCheckedChangeListener((buttonView, isChecked) -> updateTaskSummary());
            taskBoxes.add(cb);
            taskListLayout.addView(cb);
        }
    }

    private void selectAllBeanTasks() {
        for (int i = 0; i < taskBoxes.size(); i++) {
            taskBoxes.get(i).setChecked(taskIsBean.get(i));
        }
        updateTaskSummary();
    }

    private void setAllTasks(boolean checked) {
        for (CheckBox cb : taskBoxes) cb.setChecked(checked);
        updateTaskSummary();
    }

    private void updateTaskSummary() {
        int count = 0;
        int beanTotal = 0;
        for (int i = 0; i < taskBoxes.size(); i++) {
            if (taskIsBean.get(i)) beanTotal++;
            if (taskBoxes.get(i).isChecked()) count++;
        }
        taskSummary.setText("已选 " + count + " / " + taskBoxes.size() + "（京豆任务 " + beanTotal + "）");
    }

    private void saveSelection() {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < taskBoxes.size(); i++) {
            if (taskBoxes.get(i).isChecked()) {
                if (sb.length() > 0) sb.append(',');
                sb.append(taskFiles.get(i));
            }
        }
        prefs.edit().putString("selected", sb.toString()).apply();
    }

    private void startRun() {
        if (!backendReady) {
            toast("还在初始化，请稍等");
            return;
        }
        if (running) return;
        List<String> files = new ArrayList<>();
        for (int i = 0; i < taskBoxes.size(); i++) {
            if (taskBoxes.get(i).isChecked()) files.add(taskFiles.get(i));
        }
        if (files.isEmpty()) {
            toast("先勾选要执行的任务");
            return;
        }
        saveSelection();
        startRunFiles(files);
    }

    private void startOneClick() {
        if (!backendReady) {
            toast("还在初始化，请稍等");
            return;
        }
        if (running) return;
        List<String> files = new ArrayList<>();
        for (int i = 0; i < taskBoxes.size(); i++) {
            boolean bean = taskIsBean.get(i);
            taskBoxes.get(i).setChecked(bean);
            if (bean) files.add(taskFiles.get(i));
        }
        updateTaskSummary();
        saveSelection();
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
        runBtn.setEnabled(false);
        oneClickBtn.setEnabled(false);
        stopBtn.setEnabled(true);
        if (threadsBar != null) threadsBar.setEnabled(false);
        if (concurrentAccountsBox != null) concurrentAccountsBox.setEnabled(false);
        if (conc) {
            progressView.setText("正在执行…（共 " + files.size() + " 个任务，并发所有账号，任务线程 " + threads + "）");
        } else {
            progressView.setText("正在执行…（共 " + files.size() + " 个任务，线程 " + threads + "）");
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
                runBtn.setEnabled(true);
                oneClickBtn.setEnabled(true);
                stopBtn.setEnabled(false);
                if (threadsBar != null) threadsBar.setEnabled(true);
                if (concurrentAccountsBox != null) concurrentAccountsBox.setEnabled(true);
                try {
                    JSONObject o = new JSONObject(result);
                    if (!o.optBoolean("ok", false)) {
                        String msg = o.optString("message", "执行失败");
                        progressView.setText(msg);
                        setStatus(msg);
                        appendLog("执行失败: " + msg);
                    } else {
                        int done = o.optInt("done", 0);
                        int failed = o.optInt("failed", 0);
                        boolean stopped = o.optBoolean("stopped", false);
                        String msg = (stopped ? "已停止" : "执行完成") + "：成功 " + done + " / 失败 " + failed;
                        progressView.setText(msg);
                        setStatus(msg);
                        appendLog(msg);
                    }
                } catch (Throwable t) {
                    progressView.setText("执行结束");
                    setStatus("就绪");
                }
                refreshAccounts();
            });
        }, "jdook-run").start();
    }

    private void requestStop() {
        if (!running) return;
        stopBtn.setEnabled(false);
        progressView.setText("正在停止…");
        setStatus("正在停止");
        new Thread(() -> {
            try {
                Python.getInstance().getModule("runner").callAttr("stop");
            } catch (Throwable ignored) {}
        }, "jdook-stop").start();
    }

    public class UiBridge {
        public void onLine(String line) {
            appendLog(line);
        }

        public void onTaskStart(String file, String name) {
            ui.post(() -> {
                setStatus("正在执行: " + name);
                progressView.setText("正在执行: " + name + " (" + file + ")");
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
        if (checkUpdateBtn != null) checkUpdateBtn.setEnabled(false);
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
                if (checkUpdateBtn != null) checkUpdateBtn.setEnabled(true);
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
        String msg = "当前版本 v" + Updater.currentVersionName(this) + "，最新版本 " + tag
                + (body.isEmpty() ? "" : "\n\n更新说明：\n" + body)
                + "\n\n是否下载并安装新版本？";
        try {
            new AlertDialog.Builder(this)
                    .setTitle("发现新版本 " + tag)
                    .setMessage(msg)
                    .setPositiveButton("下载更新", (d, w) -> startDownloadApk(url, tag))
                    .setNegativeButton("取消", null)
                    .show();
        } catch (Throwable ignored) {
        }
    }

    private void startDownloadApk(String url, String tag) {
        if (updating) {
            toast("正在处理更新，请稍候");
            return;
        }
        updating = true;
        if (checkUpdateBtn != null) checkUpdateBtn.setEnabled(false);
        setStatus("正在下载新版本…");
        appendLog("开始下载新版本 " + tag + " …");
        new Thread(() -> {
            try {
                final String path = Updater.downloadApk(MainActivity.this, url, tag);
                ui.post(() -> {
                    updating = false;
                    if (checkUpdateBtn != null) checkUpdateBtn.setEnabled(true);
                    appendLog("新版本下载完成：" + path);
                    setStatus("下载完成");
                    installDownloaded(path);
                });
            } catch (Throwable t) {
                final String m = "下载新版本失败：" + shortMsg(t);
                ui.post(() -> {
                    updating = false;
                    if (checkUpdateBtn != null) checkUpdateBtn.setEnabled(true);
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
        if (logView == null) return;
        boolean follow = logAutoScroll || isLogAtBottom();
        logDirty = false;
        logView.setText(logBuf.toString());
        if (follow && logScroll != null) {
            logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
        }
    }

    private boolean isLogAtBottom() {
        if (logScroll == null || logScroll.getChildCount() == 0) return true;
        View child = logScroll.getChildAt(0);
        int viewport = logScroll.getHeight() - logScroll.getPaddingTop() - logScroll.getPaddingBottom();
        if (viewport <= 0) return true;
        int max = Math.max(0, child.getHeight() - viewport);
        return logScroll.getScrollY() >= max - dp(40);
    }

    private void scrollLogToTop() {
        if (logScroll == null) return;
        logScroll.post(() -> logScroll.fullScroll(View.FOCUS_UP));
    }

    private void scrollLogToBottom() {
        if (logScroll == null) return;
        logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
    }

    // ------------------------------------------------------------------ accounts

    private void showPasteDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16), dp(8), dp(16), 0);
        TextView tip = new TextView(this);
        tip.setText("粘贴京东 Cookie（pt_key / pt_pin）：\n"
                + "1. 可以直接粘贴 App 抓包里的整段 Cookie；\n"
                + "2. 也可以粘贴新账号的 Cookie 来添加新账号，已有账号则会更新 Cookie；\n"
                + "3. 支持一次粘贴多条，用换行或 & 分隔。");
        tip.setTextSize(13);
        tip.setTextColor(SUB);
        box.addView(tip);
        EditText et = new EditText(this);
        et.setHint("pt_key=...; pt_pin=...");
        et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        et.setMinLines(4);
        et.setMaxLines(8);
        box.addView(et);
        new AlertDialog.Builder(this)
                .setTitle("粘贴 Cookie")
                .setView(box)
                .setNegativeButton("取消", null)
                .setPositiveButton("导入", (d, w) -> {
                    String text = et.getText().toString();
                    handleCookie(text, "粘贴 Cookie");
                })
                .show();
    }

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
                } catch (Throwable ignored) {}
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
        accountsListLayout.removeAllViews();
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
        updateEarningsPickerLabel();
        if (pinDropped && currentTab == 3) loadEarnings();
        if (arr.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("还没有账号。点上面「网页登录添加」登录京东，或「粘贴 Cookie」导入。");
            empty.setTextSize(14);
            empty.setTextColor(SUB);
            empty.setPadding(dp(8), dp(16), dp(8), dp(16));
            accountsListLayout.addView(empty);
            return;
        }
        for (int i = 0; i < arr.length(); i++) {
            final JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            final String pin = o.optString("pin");
            LinearLayout card = row();
            card.setBackground(roundBg(CARD, 10));
            card.setPadding(dp(10), dp(8), dp(8), dp(8));
            LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            cp.bottomMargin = dp(6);
            TextView tv = new TextView(this);
            String msg = o.optString("message", "");
            StringBuilder sb = new StringBuilder();
            sb.append(pin).append("\n");
            JSONArray missing = o.optJSONArray("missing");
            if (missing != null && missing.length() > 0) {
                StringBuilder msb = new StringBuilder();
                for (int k = 0; k < missing.length(); k++) {
                    if (k > 0) msb.append("、");
                    msb.append(missing.optString(k));
                }
                sb.append("缺少：").append(msb).append("\n");
            } else {
                sb.append(msg.isEmpty() ? "就绪" : msg).append("\n");
            }
            sb.append(o.optBoolean("has_wg", false) ? "wg-sdk-token：已有" : "wg-sdk-token：无（部分玩法会跳过）");
            tv.setText(sb.toString());
            tv.setTextSize(13);
            tv.setTextColor(TEXT);
            card.addView(tv, weightLp(1));
            Button del = makeButton("删除", false);
            del.setTextSize(12);
            del.setOnClickListener(v -> confirmDelete(pin));
            card.addView(del, lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            accountsListLayout.addView(card, cp);
        }
    }

    private void confirmDelete(String pin) {
        new AlertDialog.Builder(this)
                .setTitle("删除账号")
                .setMessage("从本机移除账号 " + pin + " ？\n（Cookie 与设备资料会从本机删除）")
                .setNegativeButton("取消", null)
                .setPositiveButton("删除", (d, w) -> {
                    try {
                        Python.getInstance().getModule("runner").callAttr("delete_account", pin);
                    } catch (Throwable ignored) {}
                    refreshAccounts();
                })
                .show();
    }

    // ------------------------------------------------------------------ earnings

    private void updateEarningsPickerLabel() {
        if (earningsPickerBtn == null) return;
        earningsPickerBtn.setText("账号：" + (earningsPin.isEmpty() ? "全部账号" : earningsPin) + " ▾");
    }

    private void showEarningsAccountPicker() {
        final List<String> pins = new ArrayList<>(accountPins);
        if (pins.isEmpty()) {
            toast("还没有账号，先到「账号」页添加");
            refreshAccounts();
            return;
        }
        final List<String> labels = new ArrayList<>();
        labels.add("全部账号");
        labels.addAll(pins);
        int checked = 0;
        if (!earningsPin.isEmpty()) {
            int idx = pins.indexOf(earningsPin);
            if (idx >= 0) checked = idx + 1;
        }
        final String[] items = labels.toArray(new String[0]);
        new AlertDialog.Builder(this)
                .setTitle("选择要查看收益的账号")
                .setSingleChoiceItems(items, checked, (d, which) -> {
                    String newPin = which == 0 ? "" : pins.get(which - 1);
                    earningsPin = newPin;
                    prefs.edit().putString("earnings_pin", earningsPin).apply();
                    updateEarningsPickerLabel();
                    d.dismiss();
                    loadEarnings();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void loadEarnings() {
        if (!backendReady) return;
        final String pin = earningsPin;
        earningsView.setText("读取中…");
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
                earningsView.setText(out);
                earningsScroll.post(() -> earningsScroll.fullScroll(View.FOCUS_UP));
            });
        }, "jdook-earnings").start();
    }
}
