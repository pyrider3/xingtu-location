# 星图定位

跨平台（Linux / Windows）桌面端 **iPhone (iOS) & Android (安卓)** 模拟定位与模拟跑步工具。

## 功能特性

- **双平台支持（iOS + Android）与局域网无线连接**：
  - **iPhone (iOS)**：基于 `pymobiledevice3` 用户态隧道实现低延迟模拟定位与模拟运动，支持**自动检测开发者模式状态**、**一键显示 iOS 16+ 隐藏的「开发者模式」入口**（AMFI）以及**一键开启局域网 Wi-Fi 无线连接**。
  - **Android (安卓)**：支持 **Android 12+ 免安装原生 ADB (`cmd location`)** 以及内置轻量级 **星图安卓定位助手 APK**（兼容 Android 7–16 及国产 ROM，支持 GPS + 网络 + Fused 定位与实时配速/方向注入），并支持 **USB 一键切换无线 ADB** 及 **Android 11+ 无线调试配对码直连**。
  - 支持多设备同时接入时的快捷切换，以及图文交互式 **「向导」** 与 **「无线」** 管理弹窗。
- **高德底图与双引擎中文搜索**：
  - 内置 **高德 / 高德暗夜 / 暗夜 / 极简 / 标准 / 卫星** 六种底图样式；切换到高德底图时自动完成 **WGS-84 ↔ GCJ-02** 实时纠偏（地图清晰准确且发送给手机的始终是标准 WGS-84 坐标）。
  - 支持 **国内中文 POI / OSM 全球** 一键切换搜索，并支持直接粘贴 `纬度, 经度` 自动转换 **WGS-84 / GCJ-02 (高德/腾讯) / BD-09 (百度)** 坐标。
- **步行/跑步 · 骑行 · 驾车三模式模拟与拟真增强**：
  - 支持 **步行/跑步 (`3–20 km/h`)**、**骑行 (`8–40 km/h`)** 与 **驾车 (`15–120 km/h`)** 三种模式，自动匹配 OSRM 步行 / 骑行 / 驾车路网、速度档位与周边环线距离。
  - **目标自动停表**：支持设置目标距离 (`km`) 或目标时长 (`分钟`)，达成后自动停表并可勾选自动恢复真实定位。
  - **拟真运动物理**：支持起跑 10 秒缓加速、多圈跑道自然横向偏移（防轨迹重合）、偶发等红灯/短暂喘息停顿、步频与 GPS 漂移模拟，以及 **GPX 导入与导出**。
- **应用内检查更新**：启动时静默检测 GitHub Releases 新版本（支持语义版本与滚动提交对比），右上角红点提醒并可一键查看更新日志与下载。
- **全新工作室 UI**：全屏地图搭配悬浮圆角控制坞，支持**深色 / 浅色**界面，设备断线时自动重连、关闭时自动恢复真实定位。

---

## Windows 版安装与使用

### 方式一：直接下载 GitHub Releases（推荐）
前往本仓库的 [Releases](https://github.com/pyrider3/xingtu-location/releases) 下载：
- **`XingtuLocation-Setup-x64.exe`（推荐新电脑）**：标准安装向导，免管理员权限一键安装并创建桌面快捷方式，内置 ADB 与安卓定位助手。
- **`XingtuLocation-Windows-x64.zip`（便携免安装版）**：请务必**全部解压**整个 `星图定位` 文件夹后，双击 `星图定位\星图定位.exe` 运行（已内置防系统拦截 `.exe.config`、VC++ 运行库，若系统缺少 WebView2 会自动回退为 Edge 独立应用窗口）。

### 方式二：从源码运行或自行打包
1. **连接 iPhone**：提前安装 **Apple Devices**（Microsoft Store）或 **iTunes**（提供 Apple USB 驱动）；打开软件内「连接向导」可一键在手机上显示并开启开发者模式。
2. **连接 Android**：无需安装 iTunes！在手机开启 `开发者选项 → USB 调试` 即可。
3. 双击 [windows/启动.bat](windows/启动.bat) 或手动执行：

```bat
python -m venv .venv
.venv\Scripts\pip install -r windows\requirements.txt
.venv\Scripts\pythonw windows\win_app.py
```

如需在 Windows 上自行打包单目录绿色版 `.exe`：

```bat
windows\build_exe.bat
```

---

## Linux 版安装与使用

需要 Linux、Python 3、GTK 4、Libadwaita、PyGObject、PangoCairo、Pillow，以及：
- **iPhone**：`usbmuxd`、`libimobiledevice` 与 `pymobiledevice3`；
- **Android**：`android-tools`（`adb`）；如需在旧版安卓或国产 ROM 上使用助手 APK，可从 [Releases](https://github.com/pyrider3/xingtu-location/releases) 下载 `xingtu-android-helper.apk` 放到项目目录的 `assets/` 下。

```sh
python3 -m venv .venv
.venv/bin/pip install pymobiledevice3
./启动.sh
```

在 Arch Linux 上，系统依赖可通过以下命令安装：

```sh
sudo pacman -S python-gobject gtk4 libadwaita python-pillow usbmuxd libimobiledevice android-tools
```

如需指定外部 `pymobiledevice3` 虚拟环境路径，可设置环境变量 `XINGTU_ENV_PYTHON` 或 `PYMOBILEDEVICE3`。

---

## 使用条款与免责声明

- 本软件仅供位置服务开发调试、轨迹算法研究、地图坐标系（WGS-84 / GCJ-02 / BD-09）学习与个人合法技术交流参考，严禁用于任何违法违规、虚假打卡、作弊或侵害他人合法权益的用途；使用本软件产生的一切后果与责任由使用者自行承担。
- 地图底图使用高德地图（自动 WGS-84 ↔ GCJ-02 纠偏）、OpenStreetMap（暗夜/极简样式本地色调转换）及 Esri 卫星影像，道路贴合使用 OSRM 公共路由。
- 程序退出或点击「停止并恢复真实定位」时会自动清理模拟坐标；若手机位置仍未刷新，iPhone 请重启设备，Android 请开关一次系统定位服务。
- Windows 启动日志位于 `%LOCALAPPDATA%\XingtuLocation\startup.log`。

---

## 请我们喝杯奶茶 ☕

星图定位完全免费且开源，没有任何付费限制。如果觉得软件做得不错、帮到了你，欢迎微信扫码请作者喝杯奶茶 / 咖啡，感谢支持！

<p align="left">
  <img src="sponsor-qr.jpg" alt="微信赞赏码" width="240">
</p>
