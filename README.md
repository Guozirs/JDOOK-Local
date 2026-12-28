# JDOOK-Local

把 [addasx233/JDOOOK](https://github.com/addasx233/JDOOOK) 那套京东活动脚本做成一个本地运行的 Android App，
并在同一个 APK 里内嵌 LSPosed 模块（libxposed API 102，作用域 `com.jingdong.app.mall`）。

- 纯本地运行：内置 Python（Chaquopy）+ 隐藏 WebView 负责 H5ST / 设备指纹，所有 Cookie、令牌只存在手机本地，不经过任何服务器
- LSPosed 模块：从京东 App 里自动同步登录态（pt_key / pt_pin）和 `wg-sdk-token`（指纹 SDK 的 token）
- 任务页：京豆任务 / 统计任务分组，支持「一键完成」全部京豆任务、1–9 线程自选并发
- 日志、账号、收益统计都在 App 内查看
- 支持云更新：脚本从本仓库自动同步，App 新版本从 GitHub Releases 下载安装

## 构建

环境：JDK 17+、Android SDK（`compileSdk 37`）、Gradle 8+/9+。

```bash
# local.properties 里写 sdk.dir=<Android SDK 路径>
gradle assembleRelease
# 产物：app/build/outputs/apk/release/app-release.apk
```

- `minSdk 26`，`targetSdk 36`，仅 `arm64-v8a`
- release 默认用本机已有的调试证书签名（`ANDROID_SDK_HOME/.android/debug.keystore` 或 `~/.android/debug.keystore`），
  和 debug 包同签名，方便直接覆盖安装；想用自己的正式密钥时改 `app/build.gradle` 里的 `signingConfigs.release`
- LSPosed 模块入口：`com.jdook.local.xposed.JdookModule`，安装后在 LSPosed 里勾选京东（`com.jingdong.app.mall`）

## 目录

```
app/src/main/java/com/jdook/local/     App 主体、WebEngine、云更新 Updater、XposedManager
app/src/main/java/com/jdook/local/xposed/  LSPosed 模块（Cookie 同步 + wg-sdk-token 获取）
app/src/main/python/runner.py          Chaquopy 侧：账号、任务并发执行、日志
app/src/main/assets/tasks.json         任务列表（文件 / 名称 / 分组 bean|stats|oneclick）
app/src/main/assets/jdook/             本地化运行的 JDOOOK 脚本与 shim
prepare 脚本：
  prep_scripts.py                      从上游整理脚本资产（开发用）
  make_manifest.py                     生成 cloud/manifest.json
cloud/manifest.json                    云更新清单（文件 sha256 + 版本）
```

## 云更新

仓库：`https://github.com/Guozirs/JDOOK-Local`

1. **脚本云更新（自动）**
   - App 启动后静默拉取 `cloud/manifest.json`，逐个对比 `filesDir` 下脚本的 sha256，不一致就重新下载覆盖
   - 下载地址：`https://raw.githubusercontent.com/Guozirs/JDOOK-Local/main/app/src/main/assets/<相对路径>`
   - 只同步清单里的文件，`cache/`（账号、收益、Cookie）永远不动
   - 修改 `app/src/main/assets/` 里的脚本或 `tasks.json` 后跑 `python make_manifest.py <版本号>`，提交推送 `main` 分支即可下发生效

2. **App 自更新（Releases）**
   - 读取 `https://api.github.com/repos/Guozirs/JDOOK-Local/releases/latest`，比较 `tag_name`（如 `v1.2.0`）与已安装版本
   - 有新版本时提示下载 Release 里的 `.apk` 资产，下载到缓存后调起系统安装（需要允许「安装未知应用」）
   - 任务页右上角「检查更新」可手动触发；启动后每天自动检查一次

发布新版本的流程：

```bash
# 1. 改版本号（app/build.gradle 的 versionCode / versionName）并构建
gradle assembleRelease
# 2. 提交、推送
git commit -am "release vX.Y.Z" && git push
# 3. 在 GitHub 创建 Release，tag 用 vX.Y.Z，上传 app/build/outputs/apk/release/app-release.apk
```

## 免责声明

本项目仅供学习与技术研究使用。脚本来自上游 JDOOOK 项目，使用产生的任何风险（账号风控、活动规则变化等）由使用者自行承担，请遵守京东平台规则及相关法律法规。
