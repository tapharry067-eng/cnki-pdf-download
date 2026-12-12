#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""win_dialog.py — 枚举 Windows 顶层窗口，并可自动确认「另存为」对话框。

用法
  python win_dialog.py list                 列出所有可见顶层窗口（标题/类名/进程）
  python win_dialog.py saveas [--close]     处理当前已弹出的「另存为」窗口
  python win_dialog.py watch [--seconds N]  常驻监听，出现「另存为」即自动点保存

依赖：Python 标准库 ctypes，无需 pywin32。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

SAVEAS_TITLES = ("另存为", "Save As", "保存 As", "另存为...")

# 会弹出下载保存框的宿主进程（小写匹配）
BROWSER_PROCS = ("workbuddy-app.exe", "bitbrowser.exe", "比特浏览器.exe",
                 "msedge.exe", "chrome.exe", "firefox.exe")

_proc_cache = {}


def _text(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _cls(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd):
    p = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def _proc_name(pid):
    if pid in _proc_cache:
        return _proc_cache[pid]
    name = "?"
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, encoding="mbcs", errors="ignore")
        line = out.stdout.strip().splitlines()
        if line:
            name = line[0].split(",")[0].strip('"')
    except Exception:
        pass
    _proc_cache[pid] = name
    return name


def enum_windows(visible_only=True):
    result = []

    def cb(hwnd, _):
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        result.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return result


def find_saveas():
    """找「另存为」类窗口：标准 #32770 + 含「保存」按钮。

    标题不一定写着「另存为」——WorkBuddy 内嵌浏览器弹的框标题就是 URL，
    所以改用「浏览器宿主进程 + 有保存按钮」双重判定。
    """
    out = []
    for hwnd in enum_windows():
        if _cls(hwnd) != "#32770":
            continue
        buttons = _button_texts(hwnd)
        if not any(t.replace("&", "").startswith("保存") for _, t in buttons):
            continue
        title = _text(hwnd)
        pname = _proc_name(_pid(hwnd)).lower()
        if any(t in title for t in SAVEAS_TITLES) or any(b in pname for b in BROWSER_PROCS):
            out.append(hwnd)
    return out


def _find_child(hwnd, cls=None, text=None):
    hits = []

    def cb(h, _):
        if cls and _cls(h) != cls:
            return True
        if text is not None and _text(h) != text:
            return True
        hits.append(h)
        return True

    user32.EnumChildWindows(hwnd, EnumWindowsProc(cb), 0)
    return hits


def _click(hwnd):
    """向按钮发送 BM_CLICK。"""
    BM_CLICK = 0x00F5
    user32.SendMessageW(hwnd, BM_CLICK, 0, 0)


def _button_texts(dlg):
    btns = _find_child(dlg, cls="Button")
    return [(b, _text(b)) for b in btns]


def _filename_edit(dlg):
    """定位文件名输入框（ComboBox 内的 Edit）。"""
    edits = _find_child(dlg, cls="Edit")
    if not edits:
        return None
    for e in edits:
        parent = user32.GetParent(e)
        if parent and _cls(parent) == "ComboBox":
            return e
    return edits[0]


def do_saveas(hwnd, target_path=None):
    """点「保存」，让文件真正落盘（不是取消）。

    target_path 只取文件名部分写入文件名框——写绝对路径会触发系统
    「确认另存为」二次弹窗，反而更麻烦。
    """
    note = ""
    if target_path:
        name = os.path.basename(target_path.rstrip("\\/")) or target_path
        edit = _filename_edit(hwnd)
        if edit:
            WM_SETTEXT = 0x000C
            user32.SendMessageW(edit, WM_SETTEXT, 0, ctypes.c_wchar_p(name))
            note = " 文件名→%s" % name
        else:
            note = " 未找到文件名框"

    buttons = _button_texts(hwnd)
    target = None
    for b, t in buttons:
        t2 = t.replace("&", "")
        if t2.startswith("保存") or t2.lower().startswith("save"):
            target = b
            break
    if target is None:
        return False, "未找到保存按钮: %s" % [t for _, t in buttons]
    _click(target)
    return True, "已点击「%s」%s" % (_text(target), note)


def do_close(hwnd):
    WM_CLOSE = 0x0010
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    return True, "已发送关闭"


def cmd_list(_a):
    print("%-10s %-24s %-14s %s" % ("HWND", "CLASS", "PROC", "TITLE"))
    for hwnd in enum_windows():
        print("%-10s %-24s %-14s %s" % (hex(hwnd), _cls(hwnd)[:24],
                                        _proc_name(_pid(hwnd))[:14], _text(hwnd)[:70]))


def cmd_saveas(args):
    dlg = find_saveas()
    if not dlg:
        print("NO_DIALOG")
        return 1
    for h in dlg:
        if args.close:
            print(do_close(h)[1])
        else:
            ok, msg = do_saveas(h, args.to)
            print(("[%s] " % _proc_name(_pid(h))) + msg)
            if not ok:
                return 2
    return 0


def cmd_watch(args):
    print("WATCHING for save-as dialog ... (Ctrl+C to stop)", flush=True)
    t0 = time.time()
    handled = set()
    while True:
        if args.seconds and time.time() - t0 > args.seconds:
            print("timeout, exit")
            return 0
        for h in find_saveas():
            if h in handled:
                continue
            handled.add(h)
            ok, msg = do_saveas(h, args.to)
            print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)
            if not ok:
                # 找不到按钮就关掉，避免卡住
                print(do_close(h)[1], flush=True)
        time.sleep(0.3)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(func=cmd_list)

    ps = sub.add_parser("saveas")
    ps.add_argument("--close", action="store_true", help="只关闭不保存")
    ps.add_argument("--to", default=None, help="指定落盘全路径（写入文件名框）")
    ps.set_defaults(func=cmd_saveas)

    pw = sub.add_parser("watch")
    pw.add_argument("--seconds", type=int, default=0)
    pw.add_argument("--to", default=None, help="指定落盘全路径")
    pw.set_defaults(func=cmd_watch)

    a = p.parse_args()
    sys.exit(a.func(a) or 0)


if __name__ == "__main__":
    main()
