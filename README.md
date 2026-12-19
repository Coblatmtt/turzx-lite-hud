# TURZX Lite HUD

**把 CPU、GPU、内存和三路网络流量放进一块 8 英寸副屏。** 面向 Windows 的 800 × 1280 竖屏仪表盘，支持离线生成预览。

[English](README.en.md) · [查看原尺寸 PNG](docs/preview.png) · [配置示例](config.example.json) · [开发与测试](CONTRIBUTING.md)

<p align="center">
  <a href="docs/preview.png"><img src="docs/preview.gif" width="360" alt="点阵仪表盘的四个硬件卡片和三条流量路径，前两路汇入同一个出口" /></a>
</p>

上方四张卡片按秒记录负载。下方三条通道根据流量改变粒子密度，同一节点的路径会汇合。图中的硬件、节点和地址均为合成数据。动图以每秒 8 帧导出，设备默认每秒刷新 4 次。

## 先看效果

下载仓库 ZIP 并解压，在含 `main.py` 的目录打开普通 PowerShell。推荐 Windows 10/11 x64 和 Python 3.12 或 3.13。下面只安装 Pillow，不需要管理员权限、USB 设备或网络数据接口。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
.\.venv\Scripts\python.exe main.py --demo
```

打开 **`local-previews/demo.png`**。如果使用 Python 3.13，把第一行改为 `py -3.13 -m venv .venv`。安装依赖需要可用的包源，演示渲染本身离线运行，默认忽略本机配置。

## 连接副屏

目标设备为 **TURZX 8 英寸 USB 屏，VID:PID `1CBE:0080`**。同尺寸串口屏或其他产品 ID 需要不同驱动。实机兼容性受面板固件、Windows 已绑定的 USB 驱动和接口占用情况影响。

1. 在同一个目录安装完整依赖。首次使用可以不创建配置文件。
2. 手动退出官方 TURZX 软件与其他推屏程序，再检查设备。
3. 先在前台试运行。用 `Ctrl+C` 退出并释放设备。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --display
```

`--doctor` 检查依赖、配置、libusb 和目标设备枚举，不输出序列号。追加 `--handshake` 会打开接口并尝试写入同步包。`Frame written` 表示 USB 已接受完整帧，实际显示效果请查看面板。

卡片和通道使用 6 像素点阵，圆点以 4 倍分辨率绘制后缓存。负载达到 85% 时数字呈红色呼吸效果。CPU 温度达到 85°C 或 GPU 温度达到 83°C 时，对应温度值变红。

| 数据源 | 使用条件 | 不可用时 |
|---|---|---|
| CPU、系统内存 | psutil | 对应数值显示 `--` |
| CPU 温度 | HWiNFO64 开启 Shared Memory Support，存在可识别的封装温度读数 | 显示 `--°C` |
| GPU 与显存 | 已安装 NVIDIA 驱动并提供 NVML，默认读取索引 0 | 缺失指标显示 `--` |
| 三路流量 | 可选的 HTTP(S) JSON 接口 | 未配置时默认演示，可关闭 |

使用 [libusb Windows 支持的驱动](https://github.com/libusb/libusb/wiki/Windows)。本项目不会替换系统驱动。若检测不到设备，先核对设备管理器中的硬件 ID、连接线和驱动，再检查官方软件是否仍在运行。连续失败会尝试释放、复位并重新连接；WinUSB 不保证执行实际总线复位。

## 本地配置

```powershell
if (-not (Test-Path -LiteralPath .\config.json)) {
    Copy-Item -LiteralPath .\config.example.json -Destination .\config.json
}
```

使用 UTF-8 保存。运行时会重新读取修改，已删除的字段恢复默认值。启动时无效配置会报错；运行时无效修改保留上一份有效配置。升级旧版本时建议从新模板迁移需要的字段，未知字段会被拒绝。

| 字段 | 默认值 | 说明 |
|---|---|---|
| `rotation` | `0` | 逆时针旋转 0、90、180 或 270 度。90/270 会交换宽高，实屏优先选 0/180 |
| `top_safe_margin` | `70` | 顶部留白，0–90 像素 |
| `brightness` | `100` | 设备亮度，15–100，仅实屏生效 |
| `jpeg_quality` | `94` | USB 帧 JPEG 质量，1–100 |
| `refresh_interval_sec` | `0.25` | 每帧目标间隔，0.15–60 秒，采样随渲染循环调度 |
| `netmap_url` | `""` | 为空时不发起流量请求。填写受信任的完整接口 URL，优先 HTTPS |
| `demo_netmap` | `true` | URL 为空时显示演示流量，设为 false 显示断开 |
| `mask_network` | `false` | 用出口编号替代节点，隐藏地址与备用列表，保留自定义通道名 |
| `lanes` | 见模板 | 恰好三项，每项包含唯一 `key`、`label` 和三个 0–255 的 RGB 整数 |
| `node_rules` | 见模板 | 按顺序匹配节点，规则由 `pattern`、`name`、可选 `sub` 组成。支持前缀、字符类等简单正则，禁用分组、花括号和反向引用，空数组禁用映射 |
| `vram_tag`、`ram_tag` | `VRAM`、`RAM` | 显存与系统内存角标 |
| `font_path` | `""` | 本地可信 TTF、TTC 或 OTF 文件的绝对路径。留空使用系统字体，缺中文字体时内置标签回退到英文 |

### 网络数据

客户端只在设置 `netmap_url` 后轮询，默认每 2 秒一次，不跟随重定向，不接受 URL 里的账号密码。返回 UTF-8 JSON，最大 256 KiB。连续两次失败后清空旧流量，恢复后重新显示。`up_bps` 和 `down_bps` 沿用原字段名，单位均为**字节/秒**。界面相加后按 1024 换算；通道键需和配置对应。

```json
{
  "wan_ip": "192.0.2.88",
  "lanes": {
    "route_a": {"node": "NODE-US (203.0.113.10)", "up_bps": 240000, "down_bps": 1850000},
    "route_b": {"node": "NODE-US (203.0.113.10)", "up_bps": 64000, "down_bps": 420000},
    "direct": {"node": "DIRECT", "up_bps": 120000, "down_bps": 980000}
  },
  "standby": [{"name": "NODE-SG (198.51.100.24)", "conns": 0}]
}
```

## 命令速查

下表列出 `main.py` 后的参数。预览不会启动 USB 驱动。只有 `--save-rotation` 和 `--flip` 会修改配置。

| 参数 | 行为 |
|---|---|
| `--demo --preview local-previews/demo.png` | 生成离线 PNG。只传 `--demo` 时使用同一路径 |
| `--demo --use-config --preview local-previews/styled.png` | 合成数据搭配本地样式，可能显示私人标签 |
| `--preview local-previews/live.png --share` | 读取真实指标，隐藏节点、IP、型号和自定义标签。容量和负载仍可见 |
| `--display` 或不传参数 | 真实传感器与 USB 推屏，普通用户运行 |
| `--display --demo` | 合成数据推送到实际屏幕，使用本地显示设置 |
| `--rotation 180` | 仅覆盖本次预览或实屏方向 |
| `--save-rotation 180`、`--flip` | 保存方向后退出。翻转在 0 与 180 度之间切换 |
| `--doctor`、`--doctor --handshake` | 设备诊断、可选同步写入 |
| `--display --dev` | 开发时重新加载受信任的 `hud_renderer.py` 源码，默认关闭 |

## 可选的 Windows 管理工具

先确认前台显示正常，再退出前台实例。双击仓库根目录的 BAT，或运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\manage_turzx.ps1 -Action takeover`，可用其他动作替换 `takeover`。不指定动作时只显示帮助。**请勿以管理员身份启动 HUD。**

| 入口 | 作用 |
|---|---|
| `takeover.bat` | 检查设备，记录并按需停止、禁用根目录下指向 `TURZX.exe` 的 `TempMonitor_8` 任务，首帧写入成功后建立当前用户启动快捷方式 |
| `flip.bat` | 原子更新方向，前台命令行指定的临时角度仍优先 |
| `reset.bat` | 通过 Windows PnP 重启在线面板，多台时要求选择。需要 Windows 10 2004 或更新版本；手动启动的 HUD 请先退出 |
| `restore.bat` | 移除本次创建的启动项，请求托管进程退出，按快照恢复受管任务状态 |

只有任务或设备操作可能通过系统工具弹出 UAC。状态保存在 `%LOCALAPPDATA%\TurzxLiteHud`。接管失败会尝试回滚；若失败，请保留状态文件并重试恢复。移动或删除项目目录前先运行 `restore.bat`。自行启动的官方程序、其他启动项和驱动安装不属于脚本管理范围。

## 隐私、贡献与许可

公开截图优先使用 `--demo`。真实预览可能包含地址、型号和本地标签。不要提交 `config.json`、系统日志、设备实例 ID 或私有接口数据。参阅 [安全说明](SECURITY.md)、[开发与测试](CONTRIBUTING.md) 和 [协议与依赖说明](NOTICE.md)。

本项目为独立社区工具，按 [MIT](LICENSE) 发布，与硬件厂商无隶属关系。
