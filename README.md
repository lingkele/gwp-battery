# 设备电量 · GProBattery

在 Windows 托盘里显示罗技鼠标（以及蓝牙键盘/鼠标）的电量，带一个深色面板；
顺带把 G HUB 里最常用的两件事也做了：**调 DPI、调灯效**。
全部直接通过 HID++ 2.0 跟鼠标通信，**不需要安装 Logitech G HUB**。

已在 **G Pro Wireless（GWP）** 上实测：接收器 PID `C539`，读到 `G Pro Wireless Gaming Mouse · 60% · 3860 mV`；
同一台机器上蓝牙键盘 `Varmilo VD-1` 的电量也能一起读出来。

![托盘图标](tray-demo.png)

## 安装（推荐）

从 [Releases](https://github.com/lingkele/gwp-battery/releases) 下载 **`GProBattery-Setup.exe`**，双击安装：

- 装到 `%LOCALAPPDATA%\Programs\GProBattery`，**不需要管理员权限**、不弹 UAC；
- 自动创建开始菜单快捷方式（桌面快捷方式、开机自启可在安装界面勾选）；
- 卸载：开始菜单「卸载 设备电量」，或 Windows 设置 → 应用 → 已安装的应用；
- 卸载时可以选择保留设置与电量历史（默认保留）。

不想安装的话，`GProBattery.exe` 是单文件便携版，双击即用。

## 面板

左键单击托盘图标打开面板：

- **详情页**：当前设备的大号电量表盘、电量曲线、电压与更新时间；
  曲线右上角可以切「1 时 / 6 时 / 24 时」三种时间范围；下方可以直接勾选低电量提醒、开机自启。
- **所有设备**：列出每个设备的电量（鼠标、键盘、蓝牙设备），点一行就切回详情页并换成那台设备。
- **鼠标设置**：指针速度（DPI，100–16000，带预设）和灯效（关闭 / 常亮 / 呼吸 / 循环，
  可挑颜色、调呼吸或循环的速度），外加鼠标固件版本。改动立刻写进鼠标，G HUB 不用装。
- **使用说明**：面板里的「帮助」按钮打开同一套说明，不用翻 README。

![面板](panel-demo.png)
![所有设备](devices-demo.png)
![鼠标设置](mouse-demo.png)
![使用说明](help-demo.png)

托盘右键菜单里也能直接切换设备、「立即刷新」、切换图标样式（百分比 / 电池图形）、开关低电量提醒和开机自启。

> **看不到图标？** Windows 11 会把新图标放进隐藏区。点任务栏右下角的 `∧`，
> 把图标拖到任务栏上就会常驻。程序首次启动也会弹一次提示并打开面板。

程序是单实例的，重复双击不会再开第二个；关掉窗口后仍在托盘运行。

## 能读到哪些设备

| 设备类型 | 读取方式 |
| --- | --- |
| 罗技无线鼠标（Lightspeed / Bolt / Unifying 接收器） | HID++ 2.0，逐个 device index ping 找出在线设备 |
| 罗技鼠标用 USB 线直连（边充边用） | 同一条代码路径，device index `0xFF`；显示为「有线连接」，充电时状态是「充电中」 |
| 蓝牙键盘 / 鼠标（含非罗技品牌） | Windows 缓存的蓝牙电池服务 |

插拔数据线不需要重启：程序每轮都会重新看一眼当前接了哪些 HID++ 端点，
有线设备出现或消失时会自动重新扫描；同一只鼠标同时挂在接收器和线上时只保留有线那条。

设备的电量优先级尝试：`0x1004` UnifiedBattery → `0x1000` BatteryStatus → `0x1001` BatteryVoltage
（G Pro Wireless 只有 `0x1001`，用锂电放电曲线把大端电压换算成百分比，曲线与 Solaar 一致）。

## 已知限制

- 百分比来自电压换算，和 G HUB 显示的数字可能差 1–3%；
- 接收器不在时托盘显示「未连接」，插回后 5 秒内自动恢复；
- 只有 `0x1001` 电压功能的鼠标（如 G Pro Wireless）在充电时电压会顶到 100%，
  这时程序会显示最近一次放电读数并标注「按上次读数」，没有历史读数时才显示 100%；
- 蓝牙设备的电量是 Windows 缓存值，系统没刷新时会显示旧数据；
- 灯效只写进鼠标的 RAM（不改板载配置），所以**重插鼠标或切换板载配置后会恢复出厂灯效**，
  面板里重新点一下即可；G Pro Wireless 的 `0x8070` 有两个 zone，程序只驱动 Logo 那个；
- 指针速度和灯效只在支持对应 HID++ feature 的罗技鼠标上出现，其它设备会自动隐藏这些控件；
- 单文件 exe 首次启动会自解压到 `%TEMP%`，杀毒软件偶尔会多看它一眼。

## 自己构建

需要 Python 3.10+：

```powershell
cd gwp-battery
.\build.ps1
```

脚本会建 `.venv`、装 `hidapi / pillow / pystray / pyinstaller`、生成图标，产出三个文件：

```
dist\GProBattery.exe            便携版（单文件）
dist\GProBatteryUninstall.exe   卸载程序
dist\GProBattery-Setup.exe      安装包（内含上面两个）
```

也可以直接跑源码：

```powershell
.\.venv\Scripts\pythonw.exe app.py
```

## 文件

```
app.py             托盘 UI、轮询、通知、开机自启、设置与电量历史
installer.py       安装包（Tk 界面 + --silent 静默安装）
uninstaller.py     卸载程序（保留设置的选项、延迟自删）
gwp/hidpp.py       HID++ 2.0 传输（短/长报文、feature 发现、ping）
gwp/battery.py     电量解析、电压→百分比曲线、多设备扫描
gwp/devices.py     设备模型：把 HID++ 与蓝牙电池合并成统一列表
gwp/bluetooth.py   CfgMgr32 读 Windows 蓝牙电池属性
gwp/theme.py       颜色分级（绿 / 黄 / 红 / 灰）
gwp/mouse.py       DPI、固件版本、灯效（0x8070 COLOR_LED_EFFECTS，长报文写入）
gwp/panel.py       桌面面板（Tkinter）：表盘、曲线、所有设备页、鼠标设置页、开关
tools/             构建、截图与冒烟测试（capture.py 离屏截窗口，panel/click/setup/uninstall_smoke.py）
                   截图：python tools/panel_preview.py detail panel-demo.png --demo
                         （page 可取 detail / devices / help，加 --demo 用固定示例数据，不加则读真实硬件）
                   回归：wired_smoke.py（有线/热插拔/充电读数）、page_move.py（切页后窗口位置不变）
assets/app.ico     程序图标
build.ps1          一键构建三个 exe
```

设置保存在 `%APPDATA%\GProBattery\settings.json`，最近两天各设备的电量历史在同一目录的
`history.json`（面板里的曲线来自它）。

## 协议参考

- HID++ 2.0 位于接口 2、usage page `0xFF00`：短报文 collection（usage `0x01`）写请求，
  短/长两个 collection 都可能收到回复，所以两个都要读；
- 请求先 ping device index 1–6（直连设备用 `0xFF`）找出在线设备；
- 一个 feature 索引查询超时**不能**当成「不支持」缓存下来，否则一次瞬时丢包会让设备名
  永久读不到——这条踩过坑，`feature_index()` 现在超时只重试不写缓存；
- DPI 用 `0x2201`：`getSensorDpi` 的回复是 `sensor, 当前 DPI(大端), 默认 DPI(大端)`，
  `setSensorDpi` 只需 `sensor, hi, lo`，超出范围由鼠标自己夹紧；
- 灯效用 `0x8070`：函数号是 4 bit（`0x10` 是「函数 1 + sw id」的写法，直接传会溢出）；
  回复里 `zone, 序号, 效果 ID(大端)` 的**序号**才是写进报文的值，效果 ID 是 `0x01` 常亮、
  `0x0A` 呼吸、`0x03` 循环、`0x00` 关闭；写入必须用 20 字节长报文，
  参数是 `zone, 序号, 10 个参数字节, 持久化(0=只写 RAM), 0, 0`，颜色就是三个字节 R、G、B。

## 许可证

MIT，见 [LICENSE](LICENSE)。
