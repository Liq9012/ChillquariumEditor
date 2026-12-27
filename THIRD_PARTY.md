# 素材与依赖说明

## 游戏与本地数据

Chillquarium 由 Ben Reber 开发和发行。本工具由玩家独立制作，与游戏开发者、发行方及 Valve 无隶属或背书关系。[Steam 商店页面](https://store.steampowered.com/app/2276930/)

仓库中的 `species_data.py` 含 V7 兼容所需的场景标识、鱼包、稀有度及界面分类名称。没有随包提供游戏的原始表格、中文翻译文件、PCK、脚本、鱼类贴图或玩家存档。鱼类中文名和缩略图在用户电脑上从本地安装的游戏中读取。彩虹图由普通预览图模拟着色。请遵守适用的游戏许可，勿上传本地缓存。

## 界面

- 背景为葛饰北斋《神奈川冲浪里》，沿用本项目早期版本的裁剪图（2200 × 1637，WebP）。旧工程未记录这份数字图像的原始下载来源。
- 小丑鱼与海浪图标使用生成式图像工具为本项目独立设计，没有使用游戏贴图作为输入。PNG 和 Windows ICO 为同一图案的不同格式。

## 运行与打包

- [Python](https://www.python.org/) 提供运行环境，[Pillow](https://python-pillow.org/) 处理本地预览图。
- [pywebview](https://pywebview.flowrl.com/) 通过 Windows WebView2 显示本地页面，使用 pythonnet、clr_loader、cffi、pycparser、typing_extensions、bottle、proxy_tools 等依赖。
- [PyInstaller](https://pyinstaller.org/) 用于构建 Windows 单文件程序。Windows 运行库和 WebView2 相关组件遵循各自的许可。

第三方组件由各自的权利人提供，保留其原有许可。构建时将 Python 及主要依赖附带的许可文件一并打入程序归档。
