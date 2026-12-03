<p align="center">
  <a href="https://wiki.biligame.com/ap/%E5%B0%8F%E6%98%9F%E5%96%B5"><img src="https://patchwiki.biligame.com/images/ap/8/80/r30s6lspz0azkenoe1nyp8fj1ug1ods.png" alt="小星喵" width="160"></a>
</p>

<h1 align="center">Shiny helper</h1>

<p align="center"><strong>支持自定义路线图的外置地图助手</strong><br>《蓝色星原：旅谣》 · 绿色便携 · 截屏定位 · 无注入 · 无游戏内存读写</p>

<p align="center">
  <a href="https://github.com/bin2c/shiny-helper/releases/latest/download/Shiny.helper.exe"><img src="https://img.shields.io/badge/下载-Windows%20EXE-347866?style=for-the-badge" alt="下载 Windows EXE"></a>
  <a href="https://github.com/bin2c/shiny-helper/releases"><img src="https://img.shields.io/badge/GitHub-Releases-26364A?style=for-the-badge&logo=github" alt="查看历史版本"></a>
  <a href="https://github.com/bin2c/shiny-helper/issues/new"><img src="https://img.shields.io/badge/GitHub-问题反馈-76568A?style=for-the-badge&logo=github" alt="提交问题"></a>
</p>

<p align="center">
  <a href="#download">下载</a> · <a href="#quickstart">开始使用</a> · <a href="#features">功能</a> · <a href="#shortcuts">快捷键</a> · <a href="#faq">常见问题</a> · <a href="#development">从源码运行</a>
</p>

---

<a name="download"></a>

## 下载

| 入口 | 内容 |
| --- | --- |
| [Windows x64 单文件 EXE][windows-exe] | 下载后双击运行。转发给别人时发这一个文件即可 |
| [Windows x64 便携 ZIP][windows] | 内含同一个 EXE、说明和开源依赖许可证 |
| [最新版本与更新说明][latest] | 查看本次更新和发布附件 |
| [历史版本][releases] | 按版本下载 |
| [下载校验值 SHA-256][checksum] | 核对 EXE 和 ZIP 的完整性 |

EXE 自带运行环境。公开版首次启动会从 APBetterMap 官方发布页自动获取定位和地图资源。支持分段下载时，传输约 67 MB，中断后可重试续传。助手会校验资源并生成缓存，后续启动直接复用。缓存、设置、路线与覆盖数据保存在 EXE 旁的 `mapdesk_data` 目录。

<a name="quickstart"></a>

## 开始使用

1. 下载 **Shiny helper EXE** 并双击打开。下载 ZIP 的用户可以解压后双击里面的 `Shiny helper.exe`。
2. 首次启动保持联网，等地图准备进度走完，助手会自动进入主界面。
3. 进入游戏大世界，确认左上角小地图可见。助手状态栏会显示区域与坐标。
4. 展开「地图与路线」，可直接选择「新芽山谷扫图路线」或「弗利斯扫图路线」。也可在底图上画线，或导入自己的路线图片、坐标 JSON 和轨迹 CSV。

### 启用星彩／闪光提醒

打开「实时监控」即可使用便携版内置的识别模板。可以通过「试听」检查提示音。需要自定义模板时，把截图中的图标裁成宽高均为 **7–72 像素**的 PNG，保存为 `mapdesk_data/markers/rare-reference.png`。裁剪时保留图标主体，去掉下方距离数字。

<a name="features"></a>

## 功能

| 功能 | 说明 |
| --- | --- |
| **实时大地图** | 从小地图画面定位，在外置窗口上显示角色位置和朝向 |
| **支持导入自定义路线图** | 将新芽山谷或弗利斯的路线图片对齐到底图，也可导入坐标 JSON 和轨迹 CSV。图片需要有可识别的地形和清晰的路线 |
| **内置全图高效星彩闪光扫图路线** | Windows 公开便携版 v0.1.1 起内置新芽山谷和弗利斯的全图路线，每个区域有三条分段，打开地图列表即可选择 |
| **路线编辑** | 支持手绘、撤销、保存和导出 PNG 或 JSON |
| **奇波覆盖** | 打开「显示覆盖」开始记录，关闭时暂停并保留已扫覆盖。默认每 10 秒标记一次，骑乘半径可调，覆盖和今日提醒统计按北京时间 04:00 换日 |
| **星彩／闪光提醒** | 识别画面中的标志后弹窗并提示音，可停止沿线跟跑 |
| **单屏看图** | 支持置顶、折叠侧栏和让地图铺满助手当前窗口 |
| **可选沿线跟跑** | 使用 Windows 模拟按键。可开启自动切人或每 4 秒一次的 Shift |

<a name="shortcuts"></a>

## 快捷键

| 按键 | 功能 |
| --- | --- |
| **F8** | 开关跟跑。沿线移动时可再按一次停止 |
| **F9** | 开关地图跟随 |
| **F10** | 铺满助手当前窗口或恢复布局 |
| **Esc** | 恢复布局或取消改名 |
| **Ctrl+Z** | 撤销草稿中的上一笔 |
| **Ctrl+S** | 保存编辑 |

<a name="faq"></a>

## 常见问题

<details>
<summary>启动时找不到地图</summary>

首次启动需能从 GitHub 下载地图依赖。下载失败后可以点击「重试」或「选择已有地图」。离线准备时，可把 [APBetterMap v1.7.0 官方完整版 ZIP][ap-releases] 原样放到 EXE 旁，再打开助手。

</details>

<details>
<summary>地图一直显示搜索中</summary>

确认游戏在大世界且小地图可见，先关闭挡住小地图的面板。定位状态与捕获来源可在 `mapdesk_data/live-tracking.log` 查看。

</details>

<details>
<summary>导入的图提示路线无法确认</summary>

使用带清晰箭头的原图，或导入有序坐标。程序会补接走向明确的断口，并提示无法判定的路段。助手导出的 PNG 包含路线信息，可按原位重新导入。

</details>

<details>
<summary>闪光监控开启后又关闭</summary>

检查模板目录、文件名和图片大小。更换已经加载的模板后，重开助手即可重新加载。

</details>

<a name="development"></a>

## 从源码运行

需要 Windows x64 与 Python 3.13。

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe mapdesk.py
```

使用 `.venv\Scripts\python.exe build_portable.py` 可生成单文件 EXE 和便携 ZIP。`--map` 可指定已有的 APBetterMap 路径。依赖与素材说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。

源码也支持使用已校准的底图构建独立定位版。给打包命令加上 `--routes-only --player-maps <底图目录>`，目录里放入对齐到各自地图坐标系的 `xysg.png` 和 `fls.png`。构建结果在首次启动时直接使用打包的底图。

## 反馈与使用说明

[提交 Bug][issues] · [功能建议与现有问题][issue-list] · [版本记录][releases]

反馈时可附上应用版本、Windows 版本和具体复现步骤。截图和日志请先遮挡 UID、账号与个人路径。

这是非官方工具。地图定位基于本地画面识别，沿线跟跑会模拟键盘输入。是否允许使用第三方工具，以[游戏公平运营声明][fair-play]和运营方执行为准。

[windows-exe]: https://github.com/bin2c/shiny-helper/releases/latest/download/Shiny.helper.exe
[windows]: https://github.com/bin2c/shiny-helper/releases/latest/download/shiny-helper-windows-x64.zip
[latest]: https://github.com/bin2c/shiny-helper/releases/latest
[releases]: https://github.com/bin2c/shiny-helper/releases
[checksum]: https://github.com/bin2c/shiny-helper/releases/latest/download/SHA256SUMS.txt
[issues]: https://github.com/bin2c/shiny-helper/issues/new
[issue-list]: https://github.com/bin2c/shiny-helper/issues
[ap-releases]: https://github.com/KaCarl19/APbetterMap/releases/tag/v1.7.0
[fair-play]: https://www.taptap.cn/moment/874001843280152587?group_id=742423
