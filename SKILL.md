---
name: cnki-pdf-download
description: 按题名或篇目清单从中国知网下载论文原始 PDF，含定位、下载、核验、归档全流程。用于已知论文的单篇或限定清单下载；不用于开放式专题检索、题录导出或绕过付费墙。
---

# 知网论文 PDF 下载

已验证 13 篇（C05、范凯文、E01–E11）。以下为压缩后的最小步骤——**照此执行，不要探索替代路径**。

## 铁律（违反必失败）

1. **PDF 只在详情页底部**。检索结果页那一列的「↓」箭头给的是 **CAJ**（文件头 `KDH`），不是 PDF。
2. **点击一律用坐标**，`dom_cua_click` 对知网按钮必报 `CDP Input.dispatchMouseEvent timed out`。
3. **`tab_goto` 之后截图必报 `no rendered frame`**，连 `tab_focus` 和重试都救不回来。要能截图就必须 `tabs_new` 开新标签。
4. **按钮坐标必须用 clip 放大确认**。目测会偏 30–40px，正好点到上一行按钮（CAJ / HTML阅读）。

## 前置条件

1. 浏览器工具 `mcp__browser__*`（`tabs_new` / `tab_screenshot` / `cua_execute` / `tabs_close` / `dom_cua_get_visible_dom`）。
   工具未挂载 = 插件本会话未加载，需重启会话。
2. 知网机构登录态。检索页右上角显示机构名 + 绿色认证图标即有效。
   登录交给用户操作，不代填账号密码。
3. 目标文件夹（不存在先建）。

## 0. 启动「保存框自动确认」（每轮必做）

WorkBuddy 内嵌浏览器（宿主 `WorkBuddy-app.exe`）每点一次下载都会弹系统「另存为」框，
标题显示的是下载 URL 而不是「另存为」——CDP 的 `Browser.setDownloadBehavior` 压不住它，
只能事后把框点掉。开一个后台守护进程即可：

```bash
python "$HOME/.workbuddy/skills/cnki-pdf-download/scripts/win_dialog.py" watch --seconds 3600
```

以 `run_in_background` 启动。弹窗出现约 0.3 秒内自动点「保存」，文件落进
`%USERPROFILE%\Downloads\<知网原名>.pdf`，流程不中断。批量结束 `TaskStop` 掉即可。

- 只处理当前已弹出的：`win_dialog.py saveas`
- 想把文件名一起定好（只改文件名，不改目录）：加 `--to 名字.pdf`；
  **不要传绝对路径**，会触发「确认另存为」二次弹窗
- 只想关掉不保存：`saveas --close`
- 排查窗口归属：`win_dialog.py list`

## 主流程（每篇）

### 1. 检索并取详情页地址

```text
tab_goto(browser_id, tab, "https://kns.cnki.net/kns8s/defaultresult/index?korder=SU&kw=<题名URL编码>")
dom_cua_get_visible_dom(browser_id, tab)
```

从 snapshot 里找标题链接（`kcms2/article/abstract?v=...`），同时用它的文字核对题名。
`korder=SU` + `kw` 两参数足够，`crossids` 可省。**不要**点搜索框手动输入。

命中多条时按题名精确匹配——注意「以四川省为例」「基于…的测算」这类变体是不同文章。

### 2. 开详情页（必须新标签）

```text
tabs_new(browser_id, "https://kns.cnki.net/kcms2/article/abstract?v=...")
```

不要用 `tab_goto`，否则后面截不了图。

### 3. 滚到按钮区

```text
cua_execute(tab, [ click(560,692), keypress("PageDown"), screenshot ])
```

- 按键前**必须先 click 空白**，否则焦点不在页面，PageDown 静默失效
- 一屏不够就再来一次；跳到底部空白区时用 `PageUp` 回退
- 只差一点时用 `keypress("ArrowDown")` 连按 3–5 次微调，比 PageDown 稳
- `scroll` 动作在该页无效，别用

### 4. 定位并点击 PDF下载

按钮区固定两行：

```
CNKI AI阅读 | HTML阅读 | 原版阅读
CAJ下载     | PDF下载  | 我是作者，免费下载
```

先用 clip 放大确认（`tab_screenshot(clip={x:90, y:<按钮上沿-8>, width:340, height:55})`），
读出 PDF下载 的按钮中心再点。粗略参考：PDF下载 的 x 在 243–247 之间。

### 5. 取回文件

第 0 步的守护进程点完「保存」后，文件出现在 `%USERPROFILE%\Downloads`，
文件名是知网给的 `题名_作者.pdf`（或只有题名）。等 8–12 秒再判定。

同目录可能残留 `<uuid>.tmp`（Chromium 的半成品缓存），保存成功后它会消失；
若 10 秒后仍只有 tmp，说明保存框没被点掉，检查第 0 步的 watch 是否还在跑。

### 6. 核验

```bash
python "$HOME/.workbuddy/skills/cnki-pdf-download/scripts/verify_pdf.py" <pdf> --text [--ref <已知副本>]
```

判据优先级：
- `header_ok=true` 且 `producer` 为 `TTKN` / `ReaderEx` / `CNKI ReaderEx` → 确为知网生成
- **`pages` 与知网页面标注的页码区间一致 → 最可靠**（如 146-167+192 对应 23 页）
- `ref.verdict=SAME_DOCUMENT` → 与已知副本同一篇
- `text_ok=true` → 正文可读，直接核对题名作者
- `text_ok=false` 且带 `hint` → 字体子集重编码或无可解码层，**不是文件损坏**

不要因为 `text_ok=false` 就判定失败。知网大量 PDF 无法解码正文，页数比对才是主判据。

### 7. 归档

```bash
mv "%USERPROFILE%/Downloads/<知网原名>.pdf" "<目标>/<编号>_<作者>_<题名>_<刊名><年>(<期>).pdf"
```

题名过长保留辨识片段；同名已存在加数字后缀并比对 md5。

### 8. 清理标签

每篇处理完 `tabs_close` 掉检索页和详情页。同时开 3 个以上标签会互相干扰渲染。

## 禁止清单（均已验证失败）

| 做法 | 结果 |
|---|---|
| 点检索结果页的「↓」箭头 | 下到 CAJ（`KDH` 头），不是 PDF |
| `dom_cua_click` 点任意知网按钮 | CDP 事件派发必超时 |
| `tab_goto` 后截图 | 一律 `no rendered frame` |
| 直接导航 `bar.cnki.net/bar/download/order?id=...` | 报「来源应用不正确(01)」 |
| `tabs_new` 打开 `file://` 本地 PDF | 协议白名单仅允许 `http(s)` |
| 手点搜索框 + 输入 + 回车 | 第 1 步 URL 已覆盖，窄视口还易失焦 |
| 逆向 `getPaperDownloadInfo` 等接口 | 无账号返回 null；有账号也无需走接口 |
| 详情页标题旁的图标行找下载 | 那排只有 引文/收藏/分享/打印/订阅/编辑/荐/AI |
| 页面内 `scroll` 动作滚动 | 详情页无效，只能用键盘 |
| 不点空白直接按 PageDown | 焦点不在页面，静默失效 |
| 靠截图目测按钮坐标 | 偏 30–40px，点到上一行 |
| 期待 `.tmp` 自动变 `.pdf` | 不会，手动改名 |
| 跳过第 0 步直接点下载 | 每篇弹一次「另存为」，流程卡在原地 |
| `pip install pymupdf` | 本机安装超时，用内置脚本 |

## 异常恢复

- `no rendered frame`：`tabs_close` 后 `tabs_new` 重开该 URL（不要指望 focus 或重试）
- 页面滚动状态错乱、内容被空白区遮挡：`keypress("ArrowDown")` 小步推进，别用 PageDown/PageUp 大跳
- 点击后无下载：先截图看页面是否自己回滚了，按新位置重取坐标再点
- 冒出「另存为」窗口：`python win_dialog.py saveas` 立即点掉；反复出现说明第 0 步没生效，重跑 `setdir` + `selftest`
- 触发滑块验证 / 机构登录：交用户处理，保留页面，登录后从第 1 步续跑
- 按钮区难找：`PageDown` 两次跳到底 + `PageUp` 一次，通常正好落在按钮区

## 环境注意事项（Windows）

- python 不识别 `/c/...` 与 `/tmp`；脚本参数与 `open()` 用 `C:\...` 或同目录相对名
- 无 `pdftotext` / `fitz` / `pypdf` / `PIL`，核验只用内置 `verify_pdf.py`（纯标准库）
- 桌面路径用 `[Environment]::GetFolderPath('DesktopDirectory')`

## 批量执行

1. 先做第 0 步（`setdir` 到目标文件夹），再生成全部检索 URL（`urllib.parse.quote` 题名）
2. 逐篇独立走 1→8，**每篇重新取坐标**，绝不复用上一篇的点击位置
3. 每篇下完立即改名归档，避免多个 `.tmp` 堆积后分不清
4. 按原始清单顺序汇总：成功数、每篇页数、失败原因（无权限 / 仅 CAJ / 核验未过）
5. 篇数多时每 2–3 篇清理一次标签页

## 交付

本地文件链接 + 已核对的题名、作者、页数。按清单原始顺序报告每篇结果与失败原因。
