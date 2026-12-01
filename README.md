# 星图定位

跨平台（Linux / Windows）桌面端 **iPhone (iOS) & Android (安卓)** 模拟定位与模拟跑步工具。

## 功能特性

- **双平台支持（iOS + Android）**：
  - **iPhone (iOS)**：基于 `pymobiledevice3` 用户态隧道实现低延迟模拟定位与模拟跑步，支持**自动检测开发者模式状态**与**一键显示 iOS 16+ 隐藏的「开发者模式」入口**（AMFI）。
  - **Android (安卓)**：支持 **Android 12+ 免安装原生 ADB (`cmd location`)** 以及内置轻量级 **星图安卓定位助手 APK**（兼容 Android 7–16 及小米/华为/OPPO/vivo 等国产机型，支持 GPS + 网络定位与实时配速/方向注入）。
  - 支持多设备同时接入时的快捷切换，以及图文交互式 **「连接向导 / 新手引导」**。
- **定点传送**：地图点击或地点搜索（Nominatim）快速定位，一键将手机虚拟定位到目标坐标；支持常用地点记录与坐标复制。
- **模拟跑步**：
  - 地图自由点击绘制节点、拖拽节点微调、右键删除节点、闭合回路；
  - 支持通过 OSRM 步行路网**贴合真实道路/步道**（离线时自动回退直线）；
  - **一键生成周边跑道**（`400m操场` 标准跑道及 `1 / 3 / 5 / 10 km` 街道环线）；
  - 支持 **GPX 轨迹导入与导出**；
  - **实时配速与拟真控制**：速度滑块（`3.0 – 20.0 km/h`）与配速预设实时生效，支持**单程到达 / 环形循环 / 往返折返**、拟真步频与 GPS 微波动、视角跟随与即时暂停/继续。
- **全新工作室 UI**：全屏地图搭配悬浮圆角控制坞，支持**深色 / 浅色**界面及 **暗夜 / 极简 / 标准 / 卫星** 四种地图样式，并在设备断线时自动重连、关闭时自动恢复真实定位。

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

## 注意事项

- 地图底图使用 OpenStreetMap（暗夜/极简样式在本地进行色调转换）及 Esri 卫星影像，地点搜索使用 Nominatim，道路贴合使用 OSRM 公共步行路由。
- 程序退出或点击「停止并恢复真实定位」时会自动清理模拟坐标；若手机位置仍未刷新，iPhone 请重启设备，Android 请开关一次系统定位服务。
- Windows 启动日志位于 `%LOCALAPPDATA%\XingtuLocation\startup.log`。
