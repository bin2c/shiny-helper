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
  <a href="#download">下载</a> · <a href="#quickstart">开始使用</a> · <a href="#features">功能</a> · <a href="#manual">使用手册</a> · <a href="#shortcuts">快捷键</a> · <a href="#faq">常见问题</a> · <a href="#development">从源码运行</a>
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

EXE 内置新芽山谷和弗利斯的高清底图、路线、定位代码与运行环境，首次双击即可离线打开。两张底图经过 2× 超分和坐标对齐。设置、路线与覆盖数据保存在 EXE 旁的 `mapdesk_data` 目录。

<a name="quickstart"></a>

## 开始使用

1. 下载 **Shiny helper EXE** 并双击打开。下载 ZIP 的用户可以解压后双击里面的 `Shiny helper.exe`。
2. 进入游戏大世界，确认左上角小地图可见。助手状态栏会显示区域与坐标。
3. 展开「地图与路线」，选择两区的全图或极简路线，也可以打开「幻蝶×影蝠定向路线」。支持在底图上画线，或导入路线图片、坐标 JSON 和轨迹 CSV。

### 启用星彩／闪光提醒

打开「实时监控」即可使用便携版内置的识别模板。可以通过「试听」检查提示音。需要自定义模板时，把截图中的图标裁成宽高均为 **7–72 像素**的 PNG，保存为 `mapdesk_data/markers/rare-reference.png`。裁剪时保留图标主体，去掉下方距离数字。

<a name="features"></a>

## 功能

| 功能 | 说明 |
| --- | --- |
| **实时大地图** | 使用内置底图匹配小地图地形，在外置窗口显示角色位置和朝向。重新定位时，灰色箭头标记上次确认的位置 |
| **支持导入自定义路线图** | 将新芽山谷或弗利斯的路线图片对齐到底图，也可导入坐标 JSON 和轨迹 CSV。图片需要有可识别的地形和清晰的路线 |
| **内置全图高效星彩闪光扫图路线** | 新芽山谷和弗利斯各有三条全图分段，也可选择两区的极简路线以及幻蝶×影蝠定向路线 |
| **路线编辑** | 支持手绘、撤销、保存和导出 PNG 或 JSON |
| **奇波覆盖** | 打开「显示覆盖」开始记录，关闭时暂停并保留已扫覆盖。默认每 10 秒标记一次，骑乘半径可调，覆盖和今日提醒统计按北京时间 04:00 换日 |
| **星彩／闪光提醒** | 识别画面中的标志后弹窗并播放提示音 |
| **单屏看图** | 支持置顶、折叠侧栏和可拖动、缩放的悬浮地图 |

<a name="manual"></a>

## 使用手册

适用于 v0.1.11 离线版。进入游戏大世界并露出左上角小地图，等助手状态栏显示区域和坐标，就可以看着地图手动跑路线。

### 窗口和定位

| 按钮或操作 | 作用 |
| --- | --- |
| **单屏置顶** | 把助手缩成侧边小窗并置于其他窗口上方。再点一次恢复普通窗口。 |
| **收起侧栏 / 展开侧栏** | 折叠或恢复左侧工具栏，给地图腾出更多空间。 |
| **悬浮窗 F12** | 把助手切成无边框、置顶的纯地图小窗。按住地图左键移动窗口，右键拖动平移地图。拖动窗口边缘或角落可调整大小。再按 `F12` 恢复原窗口。 |
| **跟随角色 F9** | 地图随角色位置移动。关闭时固定当前地图和指针，再打开即可恢复。手动切换底图或预设后，可以按 `F9` 继续跟随。 |
| **全图** | 暂停跟随，恢复当前区域的全图视野。 |
| **滚轮 / 拖动** | 滚轮以鼠标所在位置为中心缩放。看图时可以拖动地图，画线时用右键拖动来平移。 |

识别到角色朝向时，金色箭头会随之旋转。朝向暂时识别不到时，箭头保留上次确认的方向。定位中断时，箭头变淡并停在上次确认的位置。重新定位成功后会继续跟随。

### 地图与路线

点击当前地图名称展开列表。选中「新芽山谷底图」或「弗利斯城邦底图」可查看对应地形。「已保存路线」用于查看当前区域通过坐标导入的路线等已保存内容。

| 内置路线 | 内容 |
| --- | --- |
| **新芽山谷扫图路线 / 弗利斯扫图路线** | 两个区域各有三条全图分段。 |
| **新芽山谷极简路线** | 14 条基础短线和 2 条可选 Boss 路线。 |
| **弗利斯极简路线** | 15 条基础短线和 2 条可选 Boss 路线。 |
| **幻蝶×影蝠定向路线** | 从迹影崖谷出发的定向路线，保留原图可辨认的两类目标窝点。 |

极简路线按原图保留独立分段。红线为基础路线，黄线为可选 Boss 路线。路线由「故障杭州人」提供参考，已对齐到内置底图。

小窗里保留路线的最低线宽和圆角描边。白色箭头标明方向，带白环的圆点标记起点。开启「显示覆盖」后，半透明青色圆形表示已经扫过的区域。

| 按钮或操作 | 作用 |
| --- | --- |
| **导入 / 导入路线图片…** | 选择 PNG、JPG、WebP 或 BMP。识别成功后，助手会提示为对齐后的路线图取名并保存。确认保存后，它会出现在地图列表。适合有清晰地形和路线的新芽山谷、弗利斯图片。 |
| **导入坐标或 JSON…** | 读取路线 JSON、轨迹 CSV 或有序坐标 TXT，并在「已保存路线」中显示。 |
| **双击地图名 / F2** | 给自己导入或保存的路线图改名。`Enter` 确认，`Esc` 取消。 |
| **×** | 从地图列表移除这张自定义路线图。确认移除后，原 PNG 文件仍保存在磁盘上。 |

### 奇波覆盖与闪光提醒

| 按钮或显示项 | 作用 |
| --- | --- |
| **显示覆盖** | 打开时显示覆盖层，并自动开启「记录路线」。关闭时隐藏覆盖层、暂停记录。再次打开会接着已有覆盖记录。 |
| **记录路线** | 开始记录时自动显示覆盖，暂停记录时仍可查看已有覆盖。记录期间会在有效坐标处标记覆盖范围，默认每 10 秒标记一次，并保存轨迹 CSV。 |
| **骑乘半径 / 应用** | 设置每次覆盖的半径，默认 55 米，可输入 `5–200` 米。点「应用」或按 `Enter`，看到「已应用」后，新半径用于后续标记。 |
| **清除覆盖** | 确认后清空当前区域的覆盖。手绘路线和已写入的轨迹 CSV 会保留。 |
| **实时监控** | 开启或关闭星彩／闪光识别。识别到图标时会弹窗、播放提示音，并增加当天的发现次数。 |
| **试听** | 试播提示音，并显示预览弹窗。 |
| **今日捕捉** | 显示当天由闪光提醒识别到的特殊奇波次数。统计和覆盖都按北京时间每天 `04:00` 换日。 |

### 路线编辑与导出

| 按钮 | 作用 |
| --- | --- |
| **画线** | 进入当前区域的底图草稿，暂停跟随。按住左键拖动画线，松开后记录这一笔。再点一次退出画线模式。 |
| **划线颜色** | 打开颜色面板。可选预设色、用色条和色板调色，或输入 HEX 色值，按「使用颜色」后应用到接下来画的线。「取消」关闭面板。 |
| **撤销** | 删除当前草稿的上一笔，等同于 `Ctrl+Z`。 |
| **保存编辑** | 保存当前视图作为下次启动的默认地图。在草稿里按这个按钮，会先提示取名并保存为新路线图。`Ctrl+S` 同样可以保存。 |
| **保存成图** | 把当前地形与路线另存为 PNG，加入地图列表。可以用它保存多个版本，之后从列表切换。 |
| **导出** | 选择「当前地图 PNG」输出当前地图和路线，或选择「全部路线 JSON」导出自定义路线坐标、草稿和已保存图层。导出的 PNG 可通过「导入」重新打开。 |

### 软件更新

在主窗口右下角点击「检查更新」。发现新版时会询问是否更新。确认后，助手会下载并校验 EXE，然后保存数据、安装更新并自动重启。路线、覆盖和设置保存在 `mapdesk_data` 目录。联网更新失败时可继续使用当前版本。

| 更新入口 | 作用 |
| --- | --- |
| **检查更新** | 立即从当前来源检查版本。选择「否」可暂缓，之后可以再次点击检查。 |
| **更新设置 → 设置 Gitee 镜像** | 输入公开 Gitee 仓库地址，使用它的更新清单。留空使用 GitHub Releases。 |
| **更新设置 → 关闭后台检查 / 开启后台检查** | 控制启动后和运行期间的后台检查。关闭后仍可手动检查。 |

<a name="shortcuts"></a>

## 快捷键

| 按键 | 功能 |
| --- | --- |
| **F9** | 开关地图跟随 |
| **F12** | 打开或关闭悬浮地图小窗 |
| **Esc** | 取消改名 |
| **Ctrl+Z** | 撤销草稿中的上一笔 |
| **Ctrl+S** | 保存编辑 |

<a name="faq"></a>

## 常见问题

<details>
<summary>启动时弹出地图下载</summary>

早期公开版需要准备外部地图资源。v0.1.4 起，下载最新版单文件 EXE 后双击即可离线打开地图。 [最新版下载][windows-exe]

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
.venv\Scripts\python.exe build_portable.py --routes-only --player-maps path\to\display-maps --tracking-maps path\to\tracking-maps
```

地图目录需包含对齐到同一坐标系的 `xysg` 和 `fls` 图像，支持 PNG 和 WebP。省略 `--tracking-maps` 时，程序会使用显示底图匹配地形。依赖与素材说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。

### 使用 Gitee 发布更新

1. 将 `update_manager.py` 中的 `VERSION` 改为本次发布的版本号，重新构建 EXE。
2. 在 Gitee 创建发行版并上传这个 EXE。复制附件的公开 HTTPS 下载链接，执行下面的命令生成 `update.json`。[Gitee 创建发行版][gitee-release]
3. 将 `update.json` 提交到 Gitee 仓库的 `main` 分支根目录。打包时可加 `--gitee-repo https://gitee.com/用户名/仓库名`，把镜像设为用户的默认更新源。

```powershell
.venv\Scripts\python.exe update_manager.py path\to\Shiny.helper.exe 'https://gitee.com/实际附件下载链接'
```

## 反馈与使用说明

[提交 Bug][issues] · [功能建议与现有问题][issue-list] · [版本记录][releases]

反馈时可附上应用版本、Windows 版本和具体复现步骤。截图和日志请先遮挡 UID、账号与个人路径。

这是使用本地画面识别的非官方工具。是否允许使用第三方工具，以[游戏公平运营声明][fair-play]和运营方执行为准。

[windows-exe]: https://github.com/bin2c/shiny-helper/releases/latest/download/Shiny.helper.exe
[windows]: https://github.com/bin2c/shiny-helper/releases/latest/download/shiny-helper-windows-x64.zip
[latest]: https://github.com/bin2c/shiny-helper/releases/latest
[releases]: https://github.com/bin2c/shiny-helper/releases
[checksum]: https://github.com/bin2c/shiny-helper/releases/latest/download/SHA256SUMS.txt
[issues]: https://github.com/bin2c/shiny-helper/issues/new
[issue-list]: https://github.com/bin2c/shiny-helper/issues
[fair-play]: https://www.taptap.cn/moment/874001843280152587?group_id=742423
[gitee-release]: https://help.gitee.com/repository/release/create
