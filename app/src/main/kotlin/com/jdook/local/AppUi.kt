package com.jdook.local

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import top.yukonga.miuix.kmp.basic.BasicComponent
import top.yukonga.miuix.kmp.basic.Button
import top.yukonga.miuix.kmp.basic.ButtonDefaults
import top.yukonga.miuix.kmp.basic.Card
import top.yukonga.miuix.kmp.basic.HorizontalDivider
import top.yukonga.miuix.kmp.basic.NavigationBar
import top.yukonga.miuix.kmp.basic.NavigationBarItem
import top.yukonga.miuix.kmp.basic.Scaffold
import top.yukonga.miuix.kmp.basic.SmallTitle
import top.yukonga.miuix.kmp.basic.SmallTopAppBar
import top.yukonga.miuix.kmp.basic.Switch
import top.yukonga.miuix.kmp.basic.Text
import top.yukonga.miuix.kmp.basic.TextButton
import top.yukonga.miuix.kmp.icon.MiuixIcons
import top.yukonga.miuix.kmp.icon.symbol.Contacts
import top.yukonga.miuix.kmp.icon.symbol.ListView
import top.yukonga.miuix.kmp.icon.symbol.Log
import top.yukonga.miuix.kmp.icon.symbol.Wallet
import top.yukonga.miuix.kmp.overlay.OverlayDialog
import top.yukonga.miuix.kmp.preference.CheckboxPreference
import top.yukonga.miuix.kmp.preference.SliderPreference
import top.yukonga.miuix.kmp.preference.SwitchPreference
import top.yukonga.miuix.kmp.symbol.toImageVector
import top.yukonga.miuix.kmp.theme.ColorSchemeMode
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.theme.ThemeController
import kotlin.math.roundToInt

fun setAppContent(activity: ComponentActivity, state: AppState, host: AppHost) {
    activity.enableEdgeToEdge()
    activity.setContent {
        val controller = remember { ThemeController(ColorSchemeMode.System) }
        MiuixTheme(controller = controller) {
            AppRoot(state, host)
        }
    }
}

@Composable
private fun AppRoot(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val titles = listOf("JDOOK", "运行日志", "账号", "收益")
    val tab = state.tab.coerceIn(0, 3)
    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = cs.background,
        topBar = {
            SmallTopAppBar(
                title = titles[tab],
                subtitle = state.status,
                navigationIcon = {
                    Box(
                        modifier = Modifier.padding(start = 14.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Image(
                            painter = painterResource(id = R.drawable.ic_logo),
                            contentDescription = "JDOOK",
                            modifier = Modifier.size(34.dp),
                        )
                    }
                },
                actions = {
                    ActionChip(
                        text = if (state.updating) "检查中…" else "检查更新",
                        onClick = { host.onCheckUpdate() },
                        enabled = !state.updating,
                        soft = true,
                        modifier = Modifier.padding(end = 14.dp),
                    )
                },
            )
        },
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = tab == 0,
                    onClick = { host.onTabSelected(0) },
                    icon = MiuixIcons.Symbol.ListView.toImageVector(),
                    label = "任务",
                )
                NavigationBarItem(
                    selected = tab == 1,
                    onClick = { host.onTabSelected(1) },
                    icon = MiuixIcons.Symbol.Log.toImageVector(),
                    label = "日志",
                )
                NavigationBarItem(
                    selected = tab == 2,
                    onClick = { host.onTabSelected(2) },
                    icon = MiuixIcons.Symbol.Contacts.toImageVector(),
                    label = "账号",
                )
                NavigationBarItem(
                    selected = tab == 3,
                    onClick = { host.onTabSelected(3) },
                    icon = MiuixIcons.Symbol.Wallet.toImageVector(),
                    label = "收益",
                )
            }
        },
    ) { padding ->
        Box(modifier = Modifier.fillMaxSize().padding(padding)) {
            when (tab) {
                0 -> TasksPage(state, host)
                1 -> LogPage(state, host)
                2 -> AccountsPage(state, host)
                else -> EarningsPage(state, host)
            }
            UpdateDialog(state, host)
            ParamsDialog(state, host)
            PasteDialog(state, host)
            DeleteDialog(state, host)
            EarningsPickerDialog(state, host)
        }
    }
}

@Composable
private fun ActionChip(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    primary: Boolean = false,
    soft: Boolean = false,
    danger: Boolean = false,
) {
    val cs = MiuixTheme.colorScheme
    val bg = when {
        primary -> if (enabled) cs.primary else cs.disabledPrimary
        soft -> if (enabled) cs.primaryContainer else cs.surfaceContainerHigh
        else -> cs.surfaceContainerHigh
    }
    val fg = when {
        primary -> if (enabled) cs.onPrimary else cs.disabledOnPrimary
        soft -> if (enabled) cs.onPrimaryContainer else cs.disabledOnSurface
        danger -> if (enabled) cs.error else cs.disabledOnSurface
        else -> if (enabled) cs.onSurface else cs.disabledOnSurface
    }
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(bg)
            .clickable(enabled = enabled) { onClick() }
            .padding(horizontal = 13.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = text,
            color = fg,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun rememberCopier(): (String, String) -> Unit {
    val ctx = LocalContext.current
    return remember(ctx) {
        { text: String, label: String ->
            try {
                val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText(label, text))
                Toast.makeText(ctx, "已复制" + label, Toast.LENGTH_SHORT).show()
            } catch (e: Throwable) {
                Toast.makeText(ctx, "复制失败", Toast.LENGTH_SHORT).show()
            }
        }
    }
}

// ------------------------------------------------------------------ tasks page

@Composable
private fun BrandBanner(title: String, subtitle: String, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .fillMaxWidth()
            .height(88.dp)
            .clip(RoundedCornerShape(22.dp))
            .background(Brush.horizontalGradient(listOf(Color(0xFFDD2118), Color(0xFFEE4F2A), Color(0xFFFB7A45)))),
    ) {
        Image(
            painter = painterResource(id = R.drawable.ic_logo),
            contentDescription = null,
            modifier = Modifier
                .align(Alignment.CenterEnd)
                .padding(end = 16.dp)
                .size(76.dp)
                .rotate(-10f)
                .alpha(0.32f),
        )
        Column(
            modifier = Modifier
                .align(Alignment.CenterStart)
                .padding(start = 20.dp, end = 96.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(text = title, color = Color.White, fontSize = 19.sp, fontWeight = FontWeight.Bold)
            Text(text = subtitle, color = Color.White.copy(alpha = 0.88f), fontSize = 12.sp, lineHeight = 16.sp)
        }
    }
}

@Composable
private fun TasksPage(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val lock = state.running || state.stopping
    val beans = state.beanTasks
    val stats = state.statTasks
    val selectedCount = state.tasks.count { state.selected.contains(it.file) }
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Spacer(Modifier.height(2.dp))
        BrandBanner(
            title = "京豆任务 · 本地执行",
            subtitle = "内置 WebView 生成设备指纹，Cookie 与参数只存本机",
        )
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.weight(1f)) {
                Text(
                    text = "已选 $selectedCount / ${state.tasks.size}",
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Medium,
                    color = cs.onSurface,
                )
                Text(
                    text = "京豆任务 ${beans.size} · 统计任务 ${stats.size}",
                    fontSize = 12.sp,
                    color = cs.onSurfaceVariantSummary,
                )
            }
            ActionChip(
                text = "全选京豆",
                onClick = {
                    state.selectBeans()
                    host.onSelectionChanged(state.selectedCsv())
                },
                enabled = !lock,
            )
            Spacer(Modifier.width(8.dp))
            ActionChip(
                text = "全不选",
                onClick = {
                    state.selectNone()
                    host.onSelectionChanged(state.selectedCsv())
                },
                enabled = !lock,
            )
        }
        Button(
            onClick = { host.onOneClick() },
            modifier = Modifier.fillMaxWidth(),
            enabled = !lock && state.tasks.isNotEmpty(),
            colors = ButtonDefaults.buttonColorsPrimary(),
        ) {
            Text(text = "一键完成（运行全部京豆任务）", fontSize = 14.sp, fontWeight = FontWeight.Medium)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
            Button(
                onClick = { host.onStartRun() },
                modifier = Modifier.weight(1f),
                enabled = !lock,
                colors = ButtonDefaults.buttonColorsPrimary(),
            ) {
                Text(text = "开始执行", fontSize = 14.sp)
            }
            Button(
                onClick = { host.onStopRun() },
                modifier = Modifier.weight(1f),
                enabled = state.running && !state.stopping,
            ) {
                Text(text = if (state.stopping) "正在停止…" else "停止", fontSize = 14.sp)
            }
        }
        Text(text = state.progress, fontSize = 12.sp, color = cs.onSurfaceVariantSummary, lineHeight = 18.sp)
        Card(modifier = Modifier.fillMaxWidth(), insideMargin = PaddingValues(0.dp)) {
            SliderPreference(
                value = state.threads.toFloat(),
                onValueChange = { v -> host.onThreadsChanged(v.roundToInt().coerceIn(1, 9)) },
                title = "线程数",
                summary = "同时执行的任务数（1-9）",
                valueText = state.threads.toString(),
                valueRange = 1f..9f,
                steps = 7,
                enabled = !lock,
            )
            HorizontalDivider()
            SwitchPreference(
                checked = state.concurrentAccounts,
                onCheckedChange = { host.onConcurrentChanged(it) },
                title = "并发所有账号",
                summary = "每个任务内所有账号同时执行",
                enabled = !lock,
            )
        }
        if (beans.isNotEmpty()) {
            SmallTitle(
                text = "京豆任务（${beans.size}）",
                insideMargin = PaddingValues(horizontal = 4.dp, vertical = 2.dp),
            )
            Card(modifier = Modifier.fillMaxWidth(), insideMargin = PaddingValues(0.dp)) {
                Column {
                    beans.forEachIndexed { idx, t ->
                        if (idx > 0) HorizontalDivider()
                        CheckboxPreference(
                            title = t.name.ifEmpty { t.file },
                            summary = t.file.removeSuffix(".py"),
                            checked = state.selected.contains(t.file),
                            onCheckedChange = { checked ->
                                state.toggleTask(t.file, checked)
                                host.onSelectionChanged(state.selectedCsv())
                            },
                            enabled = !lock,
                        )
                    }
                }
            }
        }
        if (stats.isNotEmpty()) {
            SmallTitle(
                text = "统计任务（${stats.size}）",
                insideMargin = PaddingValues(horizontal = 4.dp, vertical = 2.dp),
            )
            Card(modifier = Modifier.fillMaxWidth(), insideMargin = PaddingValues(0.dp)) {
                Column {
                    stats.forEachIndexed { idx, t ->
                        if (idx > 0) HorizontalDivider()
                        CheckboxPreference(
                            title = t.name.ifEmpty { t.file },
                            summary = t.file.removeSuffix(".py"),
                            checked = state.selected.contains(t.file),
                            onCheckedChange = { checked ->
                                state.toggleTask(t.file, checked)
                                host.onSelectionChanged(state.selectedCsv())
                            },
                            enabled = !lock,
                        )
                    }
                }
            }
        }
        if (state.tasks.isEmpty()) {
            Text(
                text = "暂无任务，等待环境初始化完成…",
                fontSize = 13.sp,
                color = cs.onSurfaceVariantSummary,
                modifier = Modifier.padding(vertical = 12.dp),
            )
        }
        Spacer(Modifier.height(16.dp))
    }
}

// ------------------------------------------------------------------ log page

@Composable
private fun LogPage(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    LaunchedEffect(state.logText, scroll.maxValue, state.logAutoScroll) {
        if (state.logAutoScroll) scroll.scrollTo(scroll.maxValue)
    }
    Column(modifier = Modifier.fillMaxSize().padding(horizontal = 14.dp, vertical = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            ActionChip(text = "清空日志", onClick = { host.onClearLog() })
            Spacer(Modifier.weight(1f))
            ActionChip(text = "顶部", onClick = { scope.launch { scroll.animateScrollTo(0) } })
            Spacer(Modifier.width(8.dp))
            ActionChip(text = "底部", onClick = { scope.launch { scroll.animateScrollTo(scroll.maxValue) } })
        }
        Spacer(Modifier.height(8.dp))
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .clip(RoundedCornerShape(16.dp))
                .background(cs.surfaceContainer),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(scroll)
                    .padding(12.dp),
            ) {
                SelectionContainer {
                    Text(
                        text = state.logText.ifEmpty { "暂无日志" },
                        fontSize = 11.sp,
                        lineHeight = 16.sp,
                        fontFamily = FontFamily.Monospace,
                        color = if (state.logText.isEmpty()) cs.onSurfaceVariantSummary else cs.onSurface,
                    )
                }
            }
        }
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.fillMaxWidth().padding(top = 6.dp),
        ) {
            Text(
                text = "自动滚动",
                fontSize = 13.sp,
                color = cs.onSurface,
                modifier = Modifier.weight(1f),
            )
            Switch(
                checked = state.logAutoScroll,
                onCheckedChange = { host.onLogAutoScrollChanged(it) },
            )
        }
    }
}

// ------------------------------------------------------------------ accounts page

private fun accountStatusText(a: AccountRow): String {
    if (a.missing.isNotEmpty()) return "缺少：" + a.missing.joinToString("、")
    return a.message.ifEmpty { "就绪" }
}

@Composable
private fun AccountsPage(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Spacer(Modifier.height(2.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            ActionChip(text = "网页登录添加", onClick = { host.onWebLogin() }, primary = true)
            ActionChip(text = "粘贴 Cookie", onClick = { state.pasteDialog = true })
            ActionChip(text = "刷新资料", onClick = { host.onRefreshProfiles() }, enabled = !state.running)
        }
        Card(modifier = Modifier.fillMaxWidth(), insideMargin = PaddingValues(0.dp)) {
            SwitchPreference(
                checked = state.autoSync,
                onCheckedChange = { host.onAutoSyncChanged(it) },
                title = "自动同步京东登录态",
                summary = "需 LSPosed 模块激活",
            )
        }
        Text(
            text = if (state.moduleActive) {
                "LSPosed 模块：已激活（在京东 App 里打开一下即可自动同步登录态与 wg-sdk-token）；若打开过京东仍没同步，请在系统设置里允许本应用「自启动 / 关联启动」、省电策略设为「无限制」（小米 HyperOS / OPPO ColorOS 默认会冻结后台应用阻断同步），并保持本应用后台运行（同步守护通知）"
            } else {
                "LSPosed 模块：未激活（可用下方网页登录或粘贴 Cookie；激活后自动同步）"
            },
            fontSize = 12.sp,
            lineHeight = 18.sp,
            color = if (state.moduleActive) cs.primary else cs.onSurfaceVariantSummary,
        )
        if (state.accounts.isEmpty()) {
            Text(
                text = "还没有账号。点上面「网页登录添加」登录京东，或「粘贴 Cookie」导入。",
                fontSize = 14.sp,
                color = cs.onSurfaceVariantSummary,
                modifier = Modifier.padding(vertical = 18.dp),
            )
        } else {
            state.accounts.forEach { a ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Box(
                                modifier = Modifier
                                    .size(40.dp)
                                    .clip(CircleShape)
                                    .background(cs.primaryContainer),
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(
                                    text = a.pin.take(1).uppercase(),
                                    fontSize = 16.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = cs.onPrimaryContainer,
                                )
                            }
                            Spacer(Modifier.width(10.dp))
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                Text(
                                    text = a.pin,
                                    fontSize = 15.sp,
                                    fontWeight = FontWeight.Medium,
                                    color = cs.onSurface,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Text(
                                    text = accountStatusText(a),
                                    fontSize = 12.sp,
                                    color = if (a.missing.isNotEmpty()) cs.error else cs.onSurfaceVariantSummary,
                                )
                                Text(
                                    text = if (a.hasWg) "wg-sdk-token：已有" else "wg-sdk-token：无（部分玩法会跳过）",
                                    fontSize = 12.sp,
                                    color = if (a.hasWg) cs.onSurfaceVariantSummary else cs.error,
                                )
                                Text(
                                    text = if (a.hasLoc) "定位参数：已有（守护豆田可用）" else "定位参数：无（守护豆田需要，打开京东 App 自动同步）",
                                    fontSize = 12.sp,
                                    color = if (a.hasLoc) cs.onSurfaceVariantSummary else cs.error,
                                )
                            }
                        }
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.padding(start = 50.dp),
                        ) {
                            ActionChip(text = "查看参数", onClick = { host.onShowParams(a.pin) })
                            ActionChip(
                                text = "删除",
                                onClick = { state.deletePin = a.pin },
                                danger = true,
                            )
                        }
                    }
                }
            }
        }
        Text(
            text = "登录只用于读取你的 pt_key / pt_pin，Cookie 只保存在本机。\n"
                + "设备信息与 x-api-eid-token 由内置 WebView 在本机生成，不上传任何服务器。\n"
                + "wg-sdk-token 由京东 App 的指纹 SDK 按设备生成（不区分账号）：LSPosed 模块从京东 App 同步一次后，本机会记住这份设备令牌，新增账号或刷新资料时会自动复用；完全没同步过时，需要它的玩法（weGame、天天刮京豆、金融、捕鱼等）运行时会自动跳过，打开一次京东 App 即可同步。\n"
                + "定位参数（area、经度、纬度）用于「守护豆田」：LSPosed 模块会从京东 App 的定位信息（请求参数 / 系统定位）里取出并随 Cookie 一起同步；京东 App 需要授予定位权限才能拿到经纬度。",
            fontSize = 12.sp,
            lineHeight = 18.sp,
            color = cs.onSurfaceVariantSummary,
        )
        Spacer(Modifier.height(16.dp))
    }
}

// ------------------------------------------------------------------ earnings page

@Composable
private fun EarningsPage(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val scroll = rememberScrollState()
    LaunchedEffect(state.earningsText) {
        scroll.scrollTo(0)
    }
    Column(modifier = Modifier.fillMaxSize().padding(horizontal = 14.dp, vertical = 8.dp)) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            ActionChip(
                text = "账号：" + state.earningsPin.ifEmpty { "全部账号" } + " ▾",
                onClick = { state.earningsPicker = true },
                modifier = Modifier.weight(1f),
            )
            ActionChip(text = "刷新收益", onClick = { host.onRefreshEarnings() })
        }
        Text(
            text = "数据来自本机 cache/earnings；点左侧可切换查看单个账号",
            fontSize = 12.sp,
            color = cs.onSurfaceVariantSummary,
            modifier = Modifier.padding(top = 6.dp),
        )
        Spacer(Modifier.height(8.dp))
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .clip(RoundedCornerShape(16.dp))
                .background(cs.surfaceContainer),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(scroll)
                    .padding(12.dp),
            ) {
                SelectionContainer {
                    Text(
                        text = state.earningsText.ifEmpty { "点「刷新收益」读取本机收益数据" },
                        fontSize = 11.sp,
                        lineHeight = 16.sp,
                        fontFamily = FontFamily.Monospace,
                        color = if (state.earningsText.isEmpty()) cs.onSurfaceVariantSummary else cs.onSurface,
                    )
                }
            }
        }
    }
}

// ------------------------------------------------------------------ dialogs

@Composable
private fun UpdateDialog(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val info = state.updateDialog ?: return
    OverlayDialog(
        show = true,
        title = "发现新版本 " + info.tag,
        summary = "当前版本 v" + info.current + "，最新版本 " + info.tag,
        onDismissRequest = { host.onDismissUpdate() },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            val notes = info.notes.trim()
            if (notes.isNotEmpty()) {
                Text(text = "更新说明：", fontSize = 13.sp, fontWeight = FontWeight.Medium, color = cs.onSurface)
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 260.dp)
                        .verticalScroll(rememberScrollState()),
                ) {
                    Text(text = notes.take(1200), fontSize = 12.sp, lineHeight = 18.sp, color = cs.onSurfaceVariantSummary)
                }
            }
            Text(text = "是否下载并安装新版本？", fontSize = 13.sp, color = cs.onSurface)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                TextButton(text = "取消", onClick = { host.onDismissUpdate() }, modifier = Modifier.weight(1f))
                TextButton(
                    text = "下载更新",
                    onClick = { host.onDownloadUpdate(info.tag, info.url) },
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }
}

@Composable
private fun ParamsDialog(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    val info = state.paramsDialog ?: return
    val copy = rememberCopier()
    val scroll = rememberScrollState()
    OverlayDialog(
        show = true,
        title = "账号参数",
        summary = info.pin.ifEmpty { "—" },
        onDismissRequest = { host.onDismissParams() },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            when {
                info.loading -> {
                    Text(text = "正在读取本机账号参数…", fontSize = 14.sp, color = cs.onSurfaceVariantSummary)
                }
                info.error.isNotEmpty() -> {
                    Text(text = info.error, fontSize = 14.sp, color = cs.error)
                }
                else -> {
                    Text(
                        text = "参数保存在本机 cache/accounts，点每项右侧「复制」或下方按钮复制。",
                        fontSize = 12.sp,
                        lineHeight = 18.sp,
                        color = cs.onSurfaceVariantSummary,
                    )
                    if (info.missing.isNotEmpty()) {
                        Text(
                            text = "缺少字段：" + info.missing.joinToString("、"),
                            fontSize = 12.sp,
                            color = cs.error,
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        ActionChip(text = "复制 Cookie", onClick = { copy(info.cookie, "Cookie") }, primary = true)
                        ActionChip(text = "复制全部 JSON", onClick = { copy(info.json, "全部参数") })
                    }
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(max = 360.dp)
                            .verticalScroll(scroll),
                    ) {
                        info.items.forEachIndexed { idx, item ->
                            if (idx > 0) HorizontalDivider()
                            Column(modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        text = item.label,
                                        fontSize = 12.sp,
                                        color = cs.onSurfaceVariantSummary,
                                        modifier = Modifier.weight(1f),
                                    )
                                    Text(
                                        text = "复制",
                                        fontSize = 12.sp,
                                        fontWeight = FontWeight.Medium,
                                        color = if (item.value.isEmpty()) cs.disabledOnSurface else cs.primary,
                                        modifier = Modifier.clickable(enabled = item.value.isNotEmpty()) {
                                            copy(item.value, item.label)
                                        },
                                    )
                                }
                                Spacer(Modifier.height(2.dp))
                                Text(
                                    text = item.value.ifEmpty { "（空）" },
                                    fontSize = 12.sp,
                                    lineHeight = 17.sp,
                                    fontFamily = FontFamily.Monospace,
                                    color = if (item.value.isEmpty()) cs.onSurfaceVariantSummary else cs.onSurface,
                                )
                                if (item.sensitive && item.value.isNotEmpty()) {
                                    Text(text = "登录凭证，请勿泄露给他人", fontSize = 11.sp, color = cs.error)
                                }
                            }
                        }
                    }
                }
            }
            TextButton(text = "关闭", onClick = { host.onDismissParams() }, modifier = Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun PasteDialog(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    if (!state.pasteDialog) return
    var text by remember { mutableStateOf("") }
    OverlayDialog(
        show = true,
        title = "粘贴 Cookie",
        onDismissRequest = { state.pasteDialog = false },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(
                text = "1. 可直接粘贴整段 Cookie（pt_key / pt_pin）；\n"
                    + "2. 也可粘贴新账号的 Cookie 添加账号，已有账号会更新；\n"
                    + "3. 支持一次粘贴多条，用换行或 & 分隔。",
                fontSize = 12.sp,
                lineHeight = 18.sp,
                color = cs.onSurfaceVariantSummary,
            )
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 120.dp, max = 220.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(cs.surfaceContainerHigh)
                    .padding(12.dp),
            ) {
                if (text.isEmpty()) {
                    Text(text = "pt_key=...; pt_pin=...", fontSize = 13.sp, color = cs.onSurfaceVariantSummary)
                }
                BasicTextField(
                    value = text,
                    onValueChange = { text = it },
                    modifier = Modifier.fillMaxSize(),
                    textStyle = TextStyle(color = cs.onSurface, fontSize = 13.sp, fontFamily = FontFamily.Monospace),
                    cursorBrush = SolidColor(cs.primary),
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                TextButton(text = "取消", onClick = { state.pasteDialog = false }, modifier = Modifier.weight(1f))
                TextButton(
                    text = "导入",
                    onClick = {
                        val content = text.trim()
                        if (content.isNotEmpty()) host.onPasteCookie(content)
                    },
                    modifier = Modifier.weight(1f),
                    enabled = text.isNotBlank(),
                )
            }
        }
    }
}

@Composable
private fun DeleteDialog(state: AppState, host: AppHost) {
    val pin = state.deletePin
    if (pin.isEmpty()) return
    OverlayDialog(
        show = true,
        title = "删除账号",
        summary = "从本机移除账号 " + pin + "？\n（Cookie 与设备资料会从本机删除）",
        onDismissRequest = { state.deletePin = "" },
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            TextButton(text = "取消", onClick = { state.deletePin = "" }, modifier = Modifier.weight(1f))
            TextButton(
                text = "删除",
                onClick = {
                    state.deletePin = ""
                    host.onDeleteAccount(pin)
                },
                modifier = Modifier.weight(1f),
            )
        }
    }
}

@Composable
private fun EarningsPickerDialog(state: AppState, host: AppHost) {
    val cs = MiuixTheme.colorScheme
    if (!state.earningsPicker) return
    OverlayDialog(
        show = true,
        title = "选择要查看收益的账号",
        onDismissRequest = { state.earningsPicker = false },
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(max = 400.dp)
                .verticalScroll(rememberScrollState()),
        ) {
            BasicComponent(
                title = "全部账号",
                summary = if (state.earningsPin.isEmpty()) "当前" else null,
                onClick = {
                    state.earningsPicker = false
                    host.onEarningsPinSelected("")
                },
            )
            state.accounts.forEach { a ->
                HorizontalDivider()
                BasicComponent(
                    title = a.pin,
                    summary = if (state.earningsPin == a.pin) "当前" else null,
                    onClick = {
                        state.earningsPicker = false
                        host.onEarningsPinSelected(a.pin)
                    },
                )
            }
            if (state.accounts.isEmpty()) {
                Text(
                    text = "还没有账号，先到「账号」页添加",
                    fontSize = 13.sp,
                    color = cs.onSurfaceVariantSummary,
                    modifier = Modifier.padding(12.dp),
                )
            }
        }
    }
}
