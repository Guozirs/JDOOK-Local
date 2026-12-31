package com.jdook.local

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject

data class TaskRow(val file: String, val name: String, val bean: Boolean)

data class AccountRow(
    val pin: String,
    val message: String,
    val missing: List<String>,
    val hasWg: Boolean,
    val hasLoc: Boolean = false,
    val enabled: Boolean,
)

data class ParamItem(
    val key: String,
    val label: String,
    val value: String,
    val sensitive: Boolean,
)

data class ParamsInfo(
    val pin: String,
    val loading: Boolean = false,
    val error: String = "",
    val cookie: String = "",
    val json: String = "",
    val items: List<ParamItem> = emptyList(),
    val missing: List<String> = emptyList(),
    val hasWg: Boolean = false,
    val addedAt: Long = 0L,
    val updatedAt: Long = 0L,
)

data class UpdateInfo(val tag: String, val url: String, val notes: String, val current: String)

interface AppHost {
    fun onTabSelected(index: Int)
    fun onThreadsChanged(threads: Int)
    fun onConcurrentChanged(value: Boolean)
    fun onLogAutoScrollChanged(value: Boolean)
    fun onClearLog()
    fun onStartRun()
    fun onOneClick()
    fun onStopRun()
    fun onCheckUpdate()
    fun onWebLogin()
    fun onPasteCookie(text: String)
    fun onRefreshProfiles()
    fun onAutoSyncChanged(value: Boolean)
    fun onDeleteAccount(pin: String)
    fun onShowParams(pin: String)
    fun onRefreshEarnings()
    fun onEarningsPinSelected(pin: String)
    fun onSelectionChanged(csv: String)
    fun onDownloadUpdate(tag: String, url: String)
    fun onDismissUpdate()
    fun onDismissParams()
}

class AppState {
    var status by mutableStateOf("初始化中…")
    var tab by mutableStateOf(0)
    var running by mutableStateOf(false)
    var stopping by mutableStateOf(false)
    var updating by mutableStateOf(false)
    var progress by mutableStateOf("勾选任务后点「开始执行」；「一键完成」会直接跑完全部京豆任务（统计任务不参与）。")
    var threads by mutableStateOf(1)
    var concurrentAccounts by mutableStateOf(true)
    var tasks by mutableStateOf<List<TaskRow>>(emptyList())
    var selected by mutableStateOf<Set<String>>(emptySet())
    var logText by mutableStateOf("")
    var logAutoScroll by mutableStateOf(true)
    var accounts by mutableStateOf<List<AccountRow>>(emptyList())
    var moduleActive by mutableStateOf(false)
    var autoSync by mutableStateOf(false)
    var earningsText by mutableStateOf("")
    var earningsPin by mutableStateOf("")
    var updateDialog by mutableStateOf<UpdateInfo?>(null)
    var paramsDialog by mutableStateOf<ParamsInfo?>(null)
    var pasteDialog by mutableStateOf(false)
    var deletePin by mutableStateOf("")
    var earningsPicker by mutableStateOf(false)

    val beanTasks: List<TaskRow>
        get() = tasks.filter { it.bean }

    val statTasks: List<TaskRow>
        get() = tasks.filter { !it.bean }

    fun getBeanFiles(): ArrayList<String> {
        val out = ArrayList<String>()
        for (t in tasks) {
            if (t.bean) out.add(t.file)
        }
        return out
    }

    fun getSelectedFiles(): ArrayList<String> {
        val out = ArrayList<String>()
        for (t in tasks) {
            if (selected.contains(t.file)) out.add(t.file)
        }
        return out
    }

    fun selectOnly(files: List<String>) {
        selected = files.toSet()
    }

    fun selectBeans() {
        val next = HashSet<String>()
        for (t in tasks) {
            if (t.bean) next.add(t.file)
        }
        selected = next
    }

    fun selectNone() {
        selected = emptySet()
    }

    fun toggleTask(file: String, checked: Boolean) {
        selected = if (checked) selected + file else selected - file
    }

    fun selectedCsv(): String {
        val sb = StringBuilder()
        for (t in tasks) {
            if (selected.contains(t.file)) {
                if (sb.isNotEmpty()) sb.append(',')
                sb.append(t.file)
            }
        }
        return sb.toString()
    }

    fun setTasksJson(json: String, selectedCsv: String) {
        val beans = ArrayList<TaskRow>()
        val stats = ArrayList<TaskRow>()
        try {
            val arr = JSONArray(json)
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val file = o.optString("file")
                if (file.isEmpty()) continue
                val name = o.optString("name")
                var group = o.optString("group", "").trim().lowercase()
                if (group.isEmpty()) {
                    group = when (file) {
                        "jd_yjwc.py" -> "oneclick"
                        "jd_beans_7days_new.py", "jd_sytj.py" -> "stats"
                        else -> "bean"
                    }
                }
                if (group == "oneclick") continue
                val row = TaskRow(file, name, group != "stats")
                if (group == "stats") stats.add(row) else beans.add(row)
            }
        } catch (e: Throwable) {
            beans.clear()
            stats.clear()
        }
        val all = beans + stats
        tasks = all
        val known = HashSet<String>()
        for (t in all) known.add(t.file)
        val next = HashSet<String>()
        for (s in selectedCsv.split(',')) {
            if (s.isNotEmpty() && known.contains(s)) next.add(s)
        }
        selected = next
    }

    fun setAccountsJson(json: String) {
        val list = ArrayList<AccountRow>()
        try {
            val arr = JSONArray(json)
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val pin = o.optString("pin")
                if (pin.isEmpty()) continue
                val missing = ArrayList<String>()
                val m = o.optJSONArray("missing")
                if (m != null) {
                    for (k in 0 until m.length()) missing.add(m.optString(k))
                }
                list.add(
                    AccountRow(
                        pin = pin,
                        message = o.optString("message"),
                        missing = missing,
                        hasWg = o.optBoolean("has_wg", false),
                        hasLoc = o.optBoolean("has_loc", false),
                        enabled = o.optBoolean("enabled", true),
                    )
                )
            }
        } catch (e: Throwable) {
            list.clear()
        }
        accounts = list
    }

    fun showParamsLoading(pin: String) {
        paramsDialog = ParamsInfo(pin = pin, loading = true)
    }

    fun setParamsJson(json: String) {
        try {
            val o = JSONObject(json)
            val pin = o.optString("pin")
            val cur = paramsDialog
            if (cur == null || cur.pin != pin) return
            if (!o.optBoolean("ok", false)) {
                paramsDialog = ParamsInfo(pin = pin, error = o.optString("message", "读取失败"))
                return
            }
            val items = ArrayList<ParamItem>()
            val arr = o.optJSONArray("items")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val it = arr.optJSONObject(i) ?: continue
                    items.add(
                        ParamItem(
                            key = it.optString("key"),
                            label = it.optString("label"),
                            value = it.optString("value"),
                            sensitive = it.optBoolean("sensitive", false),
                        )
                    )
                }
            }
            val missing = ArrayList<String>()
            val m = o.optJSONArray("missing")
            if (m != null) {
                for (k in 0 until m.length()) missing.add(m.optString(k))
            }
            paramsDialog = ParamsInfo(
                pin = pin,
                loading = false,
                error = "",
                cookie = o.optString("cookie"),
                json = o.optString("json"),
                items = items,
                missing = missing,
                hasWg = o.optBoolean("has_wg", false),
                addedAt = o.optLong("added_at", 0L),
                updatedAt = o.optLong("updated_at", 0L),
            )
        } catch (e: Throwable) {
            val cur = paramsDialog ?: return
            paramsDialog = ParamsInfo(pin = cur.pin, error = "解析参数失败：" + (e.message ?: ""))
        }
    }

    fun showUpdate(tag: String, url: String, notes: String, current: String) {
        updateDialog = UpdateInfo(tag = tag, url = url, notes = notes, current = current)
    }

    fun clearParams() {
        paramsDialog = null
    }
}
