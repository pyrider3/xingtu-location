# 星图定位

Linux 桌面端 iPhone 模拟定位与模拟跑步工具（GTK 4 + Libadwaita 原生界面）。

## 功能特性

- **定点传送**：地图点击或地点搜索（Nominatim）快速定位，一键将 iPhone 虚拟定位到目标坐标；支持常用地点记录与坐标复制。
- **模拟跑步**：
  - 地图自由点击绘制节点、拖拽节点微调、右键删除节点、闭合回路；
  - 支持通过 OSRM 步行路网**贴合真实道路/步道**（离线时自动回退直线）；
  - **一键生成周边跑道**（`400m操场` 标准跑道及 `1 / 3 / 5 / 10 km` 街道环线）；
  - 支持 **GPX 轨迹导入与导出**；
  - **实时配速与拟真控制**：速度滑块（`3.0 – 20.0 km/h`）与配速预设实时生效，支持**单程到达 / 环形循环 / 往返折返**、拟真步频与 GPS 微波动、视角跟随与即时暂停/继续。
- **全新工作室 UI**：全屏地图搭配悬浮圆角控制坞，支持**深色 / 浅色**界面及 **暗夜 / 极简 / 标准 / 卫星** 四种地图样式，并在设备断线时自动重连、关闭时自动恢复真实定位。

## 安装与启动

需要 Linux、Python 3、GTK 4、Libadwaita、PyGObject、PangoCairo、Pillow、usbmuxd 和 libimobiledevice 工具，以及已解锁并信任电脑的 iPhone（iOS 16+ 需开启开发者模式）。

```sh
python3 -m venv .venv
.venv/bin/pip install pymobiledevice3
./启动.sh
```

在 Arch Linux 上，系统依赖可通过以下命令安装：

```sh
sudo pacman -S python-gobject gtk4 libadwaita python-pillow usbmuxd libimobiledevice
```

如需指定外部 `pymobiledevice3` 虚拟环境路径，可设置环境变量 `XINGTU_ENV_PYTHON` 或 `PYMOBILEDEVICE3`。

## 注意事项

- 地图底图使用 OpenStreetMap（暗夜/极简样式在本地进行色调转换）及 Esri 卫星影像，地点搜索使用 Nominatim，道路贴合使用 OSRM 公共步行路由。
- 程序通过持久化 `pymobiledevice3` 用户态隧道（`--userspace`）维持模拟坐标与跑步更新；停止模拟或关闭窗口时会尝试调用 `clear` 恢复真实 GPS。若手机位置仍停留在模拟坐标，请重启 iPhone。
