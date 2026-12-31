package com.jdook.local;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.LinkedHashMap;
import java.util.Map;

/** In-app JD login: opens the official login page in a WebView and only reads pt_key / pt_pin. */
public class LoginActivity extends Activity {
    private static final String TAG = "JdookLogin";
    private static final String LOGIN_URL =
            "https://plogin.m.jd.com/login/login?appid=300&returnurl=https%3A%2F%2Fhome.m.jd.com%2FmyJd%2Fhome.action";
    private static final String MOBILE_UA =
            "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
                    + "Chrome/120.0.0.0 Mobile Safari/537.36";

    private WebView webView;
    private TextView status;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean finished = false;

    private int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setPadding(dp(10), dp(8), dp(10), dp(6));
        Button back = new Button(this);
        back.setText("返回");
        back.setAllCaps(false);
        back.setStateListAnimator(null);
        back.setOnClickListener(v -> finish());
        top.addView(back, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        TextView title = new TextView(this);
        title.setText("京东登录（仅提取本机 Cookie）");
        title.setTextSize(15);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(0xFF1B1B1B);
        title.setPadding(dp(8), 0, 0, 0);
        top.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        root.addView(top);

        status = new TextView(this);
        status.setText("每次打开都会清空网页登录状态，可直接登录并添加新账号（或更新已有账号）。"
                + "登录完成后点下方「我已登录，读取 Cookie」，只读取 pt_key / pt_pin（如网页里带有 wg-sdk-token 会一并保存），只保存在本机。");
        status.setTextSize(12);
        status.setTextColor(0xFF666666);
        status.setPadding(dp(12), 0, dp(12), dp(6));
        root.addView(status);

        webView = new WebView(this);
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setUserAgentString(MOBILE_UA);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setSupportMultipleWindows(false);
        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(webView, true);
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return false;
            }
        });
        root.addView(webView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        LinearLayout bottom = new LinearLayout(this);
        bottom.setPadding(dp(12), dp(8), dp(12), dp(12));
        bottom.setGravity(Gravity.CENTER_VERTICAL);
        Button extract = new Button(this);
        extract.setText("我已登录，读取 Cookie");
        extract.setAllCaps(false);
        extract.setTextColor(Color.WHITE);
        extract.setStateListAnimator(null);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0xFFD81E06);
        bg.setCornerRadius(dp(8));
        extract.setBackground(bg);
        extract.setOnClickListener(v -> tryExtract());
        bottom.addView(extract, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(bottom);

        Ui.setEdgeToEdgeContent(this, root, Color.WHITE);
        // 先清掉上一次网页登录留下的 Cookie，避免登录页自动跳成旧账号，无法添加新账号
        cm.removeAllCookies(ok -> {
            try {
                cm.flush();
            } catch (Throwable ignored) {
            }
            ui.post(() -> {
                if (!finished) webView.loadUrl(LOGIN_URL);
            });
        });
        ui.postDelayed(() -> {
            if (!finished && TextUtils.isEmpty(webView.getUrl())) {
                webView.loadUrl(LOGIN_URL);
            }
        }, 1800);
    }

    @Override
    protected void onResume() {
        super.onResume();
    }

    private Map<String, String> collectCookies() {
        Map<String, String> cookies = new LinkedHashMap<>();
        String[] urls = {
                "https://home.m.jd.com/", "https://www.jd.com/", "https://m.jd.com/",
                "https://plogin.m.jd.com/", "https://passport.jd.com/",
                "https://passport.m.jd.com/", "https://api.m.jd.com/"
        };
        CookieManager cm = CookieManager.getInstance();
        for (String url : urls) {
            String raw = cm.getCookie(url);
            if (raw == null || raw.isEmpty()) continue;
            for (Map.Entry<String, String> e : parseCookies(raw).entrySet()) {
                if (!cookies.containsKey(e.getKey())) cookies.put(e.getKey(), e.getValue());
            }
        }
        return cookies;
    }

    private String pickWg(Map<String, String> cookies) {
        if (cookies == null) return "";
        for (String name : new String[]{"wg-sdk-token", "wgSdkToken", "xReqSdkToken"}) {
            String value = cookies.get(name);
            if (value == null) continue;
            value = value.trim();
            if (value.startsWith("jdd01") && value.length() >= 100 && value.length() <= 600) return value;
        }
        return "";
    }

    private int extractAttempts = 0;

    private void tryExtract() {
        if (finished) return;
        extractAttempts = 0;
        status.setText("正在检查登录状态…");
        attemptExtract();
    }

    private void attemptExtract() {
        if (finished) return;
        Map<String, String> cookies;
        try {
            cookies = collectCookies();
        } catch (Throwable t) {
            Log.e(TAG, "collect cookies failed", t);
            toast("读取 Cookie 失败: " + t);
            return;
        }
        String ptKey = cookies.get("pt_key");
        String ptPin = cookies.get("pt_pin");
        String wg = pickWg(cookies);
        if (!TextUtils.isEmpty(ptKey) && !TextUtils.isEmpty(ptPin)) {
            deliver(ptKey, ptPin, wg);
            return;
        }
        // The login redirect can still be writing cookies; poll briefly before giving up.
        if (extractAttempts < 6) {
            extractAttempts++;
            status.setText("正在读取 Cookie，等待登录态写入…");
            ui.postDelayed(this::attemptExtract, 500);
            return;
        }
        // Some flows expose cookies only via document.cookie; ask the page once more.
        webView.evaluateJavascript("(function(){try{return document.cookie||'';}catch(e){return '';}})()", value -> {
            if (finished) return;
            String extra = value == null ? "" : value;
            if (extra.startsWith("\"") && extra.endsWith("\"") && extra.length() >= 2) {
                extra = extra.substring(1, extra.length() - 1).replace("\\\"", "\"");
            }
            Map<String, String> more = parseCookies(extra);
            Map<String, String> all = new LinkedHashMap<>(cookies);
            all.putAll(more);
            String key = all.get("pt_key");
            String pin = all.get("pt_pin");
            String wg2 = pickWg(all);
            if (!TextUtils.isEmpty(key) && !TextUtils.isEmpty(pin)) {
                deliver(key, pin, wg2);
            } else {
                status.setText("还没检测到登录成功，请先完成登录，再点「我已登录，读取 Cookie」。");
                toast("还没检测到登录成功，请先完成登录再试");
            }
        });
    }

    private Map<String, String> parseCookies(String raw) {
        Map<String, String> map = new LinkedHashMap<>();
        if (raw == null) return map;
        for (String part : raw.split(";")) {
            String item = part.trim();
            int eq = item.indexOf('=');
            if (eq <= 0) continue;
            map.put(item.substring(0, eq).trim(), item.substring(eq + 1).trim());
        }
        return map;
    }

    private void deliver(String ptKey, String ptPin, String wg) {
        if (finished) return;
        finished = true;
        try {
            Intent data = new Intent();
            data.putExtra("cookie", "pt_key=" + ptKey + "; pt_pin=" + ptPin + ";");
            if (!TextUtils.isEmpty(wg)) data.putExtra("wg_token", wg);
            setResult(RESULT_OK, data);
            toast(TextUtils.isEmpty(wg) ? "已读取登录态" : "已读取登录态（含 wg-sdk-token）");
            finish();
        } catch (Throwable t) {
            toast("读取 Cookie 失败: " + t);
            finished = false;
        }
    }

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }
}
