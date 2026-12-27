<img src="web/static/img/clownfish.png" width="96" align="right" alt="小丑鱼与海浪">

# Chillquarium 存档修改器

用于 Windows 版 Chillquarium 的非官方 V7 存档编辑工具。支持修改总览数值、管理鱼和鱼缸、编辑图鉴以及备份还原。界面使用中文，所有存档操作在本机进行。

**写入前请完全退出游戏，等待 Steam 云同步完成。** 第一次使用建议另外复制一份完整的 V7 文件夹。游戏更新后，先在副本上验证存档格式。

## 开始使用

1. 将 `Chillquarium存档修改器.exe` 放在普通可写目录，双击启动。需要 Windows 10/11 x64 和 Microsoft Edge WebView2 运行时。
2. 程序自动定位 `%APPDATA%\Godot\app_userdata\Chillquarium\V7`。如果有多份存档，在「存档」页检查当前路径，粘贴目标目录并点击「应用路径」。
3. 首次读取时会查找 Steam 游戏库，在后台读取本机 `Chillquarium.pck` 的鱼类贴图和中文名。可在「存档 → 设置游戏目录」选中 `Chillquarium.exe`，点「仅保存路径」即可重新生成图片，无需启动游戏。
4. 在总览修改数值，点击顶部「保存」或按 Ctrl+S。鱼类、鱼缸和图鉴的操作在各自的确认或应用按钮处立即写入。重新读取、切换存档或还原会重填总览表单，请先保存要保留的输入。

窗口默认 1137 × 941，随桌面可用空间收缩。内嵌窗口使用本机回环服务，端口从 8765 起自动选择，不需要配置公网访问。

## 功能

| 页面 | 可执行的操作 |
| --- | --- |
| 总览 | 修改金钱、每秒被动收入、已开鱼苗包数和四项保底计时。金钱按元输入，按分保存，四舍五入到分。拉满为预填值，未修改的字段不提交 |
| 鱼类 | 筛选、排序、连续添加、双击编辑、批量成年、上锁、调色、移动和删除。可编辑等级、经验、昵称和稀有度。建议保留物种默认稀有度 |
| 鱼缸 | 编辑昵称、容量、灯光和底砂，批量扩容。切换水体前请移出所有鱼 |
| 图鉴 | 设置单个或多个物种的形态，切换未收录和未养成状态。全部解锁会为兼容表中的 182 个物种建立记录，包括原先缺失的条目 |
| 存档 | 切换 V7 路径、选择游戏安装目录、立即备份、还原或删除本工具创建的备份 |

没有找到游戏或资源格式不兼容时，显示英文标识和原创小丑鱼占位图。普通、彩色、金色预览取自本地游戏，彩虹为模拟效果。缓存保存在 `%LOCALAPPDATA%\ChillquariumEditor\fish.zip`，资源包大小或修改时间变化时重新生成。删除缓存不影响游戏存档。

## 备份与恢复

- 单文件版在 EXE 旁读写 `config.json` 和 `backups/`，源码版使用项目根目录。移动程序前请一并保留配置和备份。不要把个人配置、备份、缓存或游戏安装文件传到仓库。
- 备份覆盖工具可编辑的全部文件，即 `globals.save` 和 `tank_*_objects.save`。不会改写游戏自身的 Backup 子目录、Steam 账户配置或其他文件。
- 新备份位于 `backups/editor-v2/<存档路径标识>/`。每个目录通常保留 50 份，清理仅处理有对应清单且通过校验的备份。根目录中旧版时间戳备份可查看，文件集合与当前存档一致时可尝试还原，工具不会自动清理或手动删除旧版备份。
- 还原会先检查备份内容和结构，再备份当前文件。当前存档损坏时，仍可在原路径的「存档」页选择有效备份恢复。若目录位置发生变化，先确认路径和备份来源。
- 写入前核对目录、文件集合及内容版本。检测到外部修改时，请重新读取并再次选择目标。游戏运行或状态未知时拒绝写入。逐文件替换并回读校验，处理写入异常时尝试回滚。断电、强制结束进程或磁盘故障仍可能中断写入，请保留独立副本。

## 源码运行

在项目根目录使用 Windows x64 与 Python 3.14。读取本地中文名需要标准库中的 `compression.zstd`。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe web/launcher.py
```

也可运行 `python web/server.py` 使用系统浏览器。此模式下关闭网页后，回到终端按 Ctrl+C 停止本地服务。

## 测试和打包

下列命令假设已启用虚拟环境。JavaScript 语法检查需要 Node.js。测试只使用临时合成存档和模拟贴图，不需要安装游戏。

```powershell
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
node --check web/static/app.js
python -m PyInstaller --noconfirm --distpath release ChillquariumWeb.spec
python tools/check_package.py
```

产物位于 `release/Chillquarium存档修改器.exe`。打包配置只收录指定的五个网页静态文件。检查脚本核对静态文件内容、必要模块和敏感文件名，并输出 SHA-256。仓库的 Windows 工作流执行测试和打包检查，不自动发布。

## 权利说明

本项目保留版权，暂未授予开放源代码许可。详见 [LICENSE](LICENSE)。游戏名称用于标明兼容对象。背景《神奈川冲浪里》、原创图标及依赖见 [第三方说明](THIRD_PARTY.md)。
