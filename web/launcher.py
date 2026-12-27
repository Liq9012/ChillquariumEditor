#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chillquarium 存档修改器 · 桌面内嵌窗口启动器

在 127.0.0.1 上启动本地服务，然后用 pywebview（Windows 下走 Edge WebView2）
打开一个原生窗口加载网页界面。这样打包后仍是单个 exe、双击即用。

用法：
    python launcher.py            # 内嵌窗口（默认）
    python launcher.py --browser  # 退回系统默认浏览器
"""
from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from web import server  # noqa: E402

WINDOW_TITLE = "Chillquarium 存档修改器"

# 默认窗口大小：用户实际使用并微调后的尺寸（外框 1137×941，客户区约 1121×902）。
WINDOW_WIDTH = 1137
WINDOW_HEIGHT = 941


def _work_area() -> tuple[int, int]:
    """返回桌面可用区域（去掉任务栏）的宽高；取不到时返回 (0, 0)。"""
    if sys.platform != "win32":
        return 0, 0
    try:
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        rect = RECT()
        # SPI_GETWORKAREA
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.right - rect.left, rect.bottom - rect.top
    except Exception:
        pass
    return 0, 0


def _window_size() -> tuple[int, int]:
    """默认尺寸，屏幕较小时按可用区域收缩，避免标题栏/内容超出屏幕。"""
    try:
        work_w, work_h = _work_area()
    except Exception:
        return WINDOW_WIDTH, WINDOW_HEIGHT
    if not work_w or not work_h:
        return WINDOW_WIDTH, WINDOW_HEIGHT
    width = min(WINDOW_WIDTH, max(1000, work_w - 60))
    height = min(WINDOW_HEIGHT, max(700, work_h - 60))
    return int(width), int(height)


def _open_browser_and_serve(url: str, httpd, thread) -> None:
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    print("已在浏览器打开：%s" % url)
    print("关闭此窗口即停止服务。")
    try:
        thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        httpd.server_close()


def _run_webview(url: str) -> bool:
    """尝试用 pywebview 开原生窗口；成功返回 True。"""
    try:
        import webview  # type: ignore
    except Exception as exc:  # noqa: BLE001
        print("未安装 pywebview（%s），改用浏览器模式。" % exc, file=sys.stderr)
        return False

    try:
        width, height = _window_size()
        print("  窗口：%d × %d" % (width, height))
        webview.create_window(
            WINDOW_TITLE,
            url,
            width=width,
            height=height,
            min_size=(940, 620),
            background_color="#f4eddd",
            text_select=True,
        )
        webview.start(debug=False)
        return True
    except Exception as exc:  # noqa: BLE001
        print("内嵌窗口启动失败（%s），改用浏览器模式。" % exc, file=sys.stderr)
        return False


def main() -> None:
    force_browser = "--browser" in sys.argv[1:]

    try:
        httpd, port = server.make_server(8765)
    except OSError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

    url = "http://127.0.0.1:%d/" % port
    print("=" * 56)
    print("  Chillquarium 存档修改器 · 桌面内嵌窗口")
    print("  服务地址：%s" % url)
    print("  存档目录：%s" % (server.resolve_save_dir() or "（未找到）"))
    print("=" * 56)

    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    ok = False
    if not force_browser:
        ok = _run_webview(url)

    if ok:
        # 窗口关闭后收尾
        try:
            httpd.shutdown()
        finally:
            httpd.server_close()
        return

    _open_browser_and_serve(url, httpd, thread)


if __name__ == "__main__":
    main()
