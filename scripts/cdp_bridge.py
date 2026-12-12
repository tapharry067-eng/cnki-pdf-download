#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cdp_bridge.py — 通过 Chrome DevTools Protocol 直连 WorkBuddy 内嵌浏览器。

用途：把知网 PDF 下载从「浏览器下载管线」里彻底摘出来，避免每次都弹
系统「另存为」窗口。

子命令
  targets                 列出当前标签页（标题 + URL）
  cookies [--domain D]    导出指定域名 cookie（JSON 到 stdout）
  setdir <dir>            设置浏览器级静默下载目录（不弹窗）
  fetch <url> -o <file>   用浏览器 cookie 直接 HTTP 下载（推荐，最稳）

依赖：仅 Python 标准库。
"""
import argparse
import base64
import json
import os
import socket
import struct
import sys
import urllib.error
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")


# --------------------------------------------------------------------------
# 最小 WebSocket 客户端（RFC 6455，仅客户端发起的文本帧）
# --------------------------------------------------------------------------
class WS:
    def __init__(self, url, timeout=30):
        if not url.startswith("ws://"):
            raise RuntimeError("only ws:// supported: %s" % url)
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("handshake closed")
            buf += chunk
        head, _, self.buf = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n")[0]
        if b" 101 " not in status:
            raise RuntimeError("handshake failed: %s" % status.decode("latin-1"))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj):
        data = json.dumps(obj).encode()
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + body)

    def recv(self):
        while True:
            b0, b1 = self._read(2)
            opcode = b0 & 0x0F
            masked = b1 & 0x80
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionError("websocket closed by peer")
            if opcode == 0x9:
                continue  # ping，忽略
            if opcode in (0x1, 0x2, 0x0):
                return json.loads(payload.decode("utf-8"))

    def call(self, method, params=None, timeout=30):
        mid = getattr(self, "_mid", 0) + 1
        self._mid = mid
        self.send({"id": mid, "method": method, "params": params or {}})
        self.sock.settimeout(timeout)
        while True:
            msg = self.recv()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s -> %s" % (method, msg["error"]))
                return msg.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# 端口发现
# --------------------------------------------------------------------------
def _read_devtools_port(profile_dir):
    f = os.path.join(profile_dir, "DevToolsActivePort")
    if not os.path.isfile(f):
        return None
    try:
        with open(f, "r", encoding="utf-8", errors="ignore") as fh:
            port = int(fh.readline().strip())
        return port
    except Exception:
        return None


def _alive(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port,
                                    timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def find_browser():
    """返回 (port, version_info)。优先环境变量，其次扫描 bitbrowser 缓存目录。"""
    candidates = []
    env = os.environ.get("CDP_PORT")
    if env:
        candidates.append(int(env))

    roots = []
    if os.environ.get("USERPROFILE"):
        roots.append(os.path.join(os.environ["USERPROFILE"], "AppData", "Roaming", "BitBrowser"))
    for extra in ("D:\\bitbrowser-cache", "C:\\bitbrowser-cache",
                  os.path.join(os.environ.get("LOCALAPPDATA", ""), "BitBrowser")):
        if extra and os.path.isdir(extra):
            roots.append(extra)

    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            for name in os.listdir(root):
                port = _read_devtools_port(os.path.join(root, name))
                if port:
                    candidates.append(port)
        except Exception:
            continue
        port = _read_devtools_port(root)
        if port:
            candidates.append(port)

    seen = set()
    for port in candidates:
        if port in seen:
            continue
        seen.add(port)
        info = _alive(port)
        if info and "webSocketDebuggerUrl" in info:
            return port, info
    raise RuntimeError("找不到可用的 CDP 端口（浏览器需以 --remote-debugging-port 启动）")


def connect():
    port, info = find_browser()
    return WS(info["webSocketDebuggerUrl"]), port


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def cmd_targets(_args):
    port, _ = find_browser()
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as r:
        tabs = json.loads(r.read().decode("utf-8"))
    for t in tabs:
        if t.get("type") != "page":
            continue
        print("%-6s %s\n       %s" % (t.get("id", "")[:6], (t.get("title") or "")[:60],
                                      (t.get("url") or "")[:140]))


def get_cookies(ws, domain=None):
    res = ws.call("Storage.getCookies", {})
    cookies = res.get("cookies", [])
    if domain:
        cookies = [c for c in cookies if domain.lstrip(".") in c.get("domain", "")]
    return cookies


def cmd_cookies(args):
    ws, _ = connect()
    try:
        cookies = get_cookies(ws, args.domain)
    finally:
        ws.close()
    print(json.dumps([{k: c.get(k) for k in ("name", "value", "domain", "path", "expires")}
                      for c in cookies], ensure_ascii=False, indent=1))


def cmd_setdir(args):
    target = os.path.abspath(args.dir)
    os.makedirs(target, exist_ok=True)
    ws, port = connect()
    try:
        ws.call("Browser.setDownloadBehavior", {
            "behavior": "allow",
            "downloadPath": target,
            "eventsEnabled": True,
        })
    finally:
        ws.close()
    print("OK port=%s downloadPath=%s" % (port, target))


def cmd_selftest(args):
    """自检：本地起服务返回带 attachment 头的 PDF，验证「静默下载」是否生效。"""
    import http.server
    import socketserver
    import threading
    import time

    target = os.path.abspath(args.dir)
    os.makedirs(target, exist_ok=True)
    for f in list(os.listdir(target)):
        if f.lower().startswith("cdp_selftest"):
            try:
                os.remove(os.path.join(target, f))
            except OSError:
                pass

    body = b"%PDF-1.4\n% cdp selftest\n" + b"0" * 4000 + b"\n%%EOF\n"

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", 'attachment; filename="cdp_selftest.pdf"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), H)
    srv_port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    ws, cdp_port = connect()
    got = None
    try:
        ws.call("Browser.setDownloadBehavior", {
            "behavior": "allow",
            "downloadPath": target,
            "eventsEnabled": True,
        })
        tid = ws.call("Target.createTarget",
                      {"url": "http://127.0.0.1:%d/dl" % srv_port})["targetId"]
        deadline = time.time() + 20
        while time.time() < deadline:
            files = [f for f in os.listdir(target)
                     if f.lower().startswith("cdp_selftest") and not f.endswith(".crdownload")]
            if files:
                got = files[0]
                if os.path.getsize(os.path.join(target, got)) >= len(body) - 10:
                    break
            time.sleep(0.3)
        try:
            ws.call("Target.closeTarget", {"targetId": tid})
        except Exception:
            pass
    finally:
        ws.close()
        httpd.shutdown()

    if got:
        path = os.path.join(target, got)
        print(json.dumps({"silent_download": True, "cdp_port": cdp_port,
                          "file": path, "bytes": os.path.getsize(path)},
                         ensure_ascii=False, indent=1))
    else:
        print(json.dumps({
            "silent_download": False, "cdp_port": cdp_port,
            "hint": "文件未落盘：可能弹了「另存为」，或该内核不支持 Browser.setDownloadBehavior",
        }, ensure_ascii=False, indent=1))
        sys.exit(3)


def cmd_fetch(args):
    ws, _ = connect()
    try:
        cookies = get_cookies(ws, args.domain)
    finally:
        ws.close()
    if not cookies:
        raise RuntimeError("没有匹配的 cookie，确认浏览器已登录且 --domain 正确")

    cookie_hdr = "; ".join("%s=%s" % (c["name"], c["value"]) for c in cookies)
    headers = {
        "Cookie": cookie_hdr,
        "User-Agent": UA,
        "Accept": "application/pdf,application/octet-stream,*/*",
    }
    if args.referer:
        headers["Referer"] = args.referer

    req = urllib.request.Request(args.url, headers=headers)
    out = args.out
    with urllib.request.urlopen(req, timeout=args.timeout) as r:
        data = r.read()
        final = r.geturl()
        ctype = r.headers.get("Content-Type", "")
        disp = r.headers.get("Content-Disposition", "")

    with open(out, "wb") as fh:
        fh.write(data)

    ok = data[:5] == b"%PDF-"
    print(json.dumps({
        "out": out,
        "bytes": len(data),
        "is_pdf": ok,
        "content_type": ctype,
        "content_disposition": disp,
        "final_url": final,
    }, ensure_ascii=False, indent=1))
    if not ok:
        sys.exit(2)


def main():
    p = argparse.ArgumentParser(description="CDP bridge for WorkBuddy embedded browser")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("targets", help="列出标签页").set_defaults(func=cmd_targets)

    pc = sub.add_parser("cookies", help="导出 cookie")
    pc.add_argument("--domain", default=None)
    pc.set_defaults(func=cmd_cookies)

    ps = sub.add_parser("setdir", help="设置静默下载目录")
    ps.add_argument("dir")
    ps.set_defaults(func=cmd_setdir)

    pt = sub.add_parser("selftest", help="自检静默下载是否生效")
    pt.add_argument("--dir", default=os.path.join(
        os.environ.get("USERPROFILE", "."), "Downloads", "_cdp_selftest"))
    pt.set_defaults(func=cmd_selftest)

    pf = sub.add_parser("fetch", help="直接用浏览器 cookie 下载")
    pf.add_argument("url")
    pf.add_argument("-o", "--out", required=True)
    pf.add_argument("--domain", default="cnki.net")
    pf.add_argument("--referer", default=None)
    pf.add_argument("--timeout", type=int, default=180)
    pf.set_defaults(func=cmd_fetch)

    args = p.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
