# cnki-pdf-download

面向 WorkBuddy 的中国知网（CNKI）技能。按题名或篇目清单，下载论文原始 PDF，含定位、下载、核验、归档全流程。

**不绕过付费墙**——它只是自动化操作浏览器点击知网页面上的原生下载按钮，能下到什么取决于当前机构会话的权限。

## 安装位置

```
~/.workbuddy/skills/cnki-pdf-download/
├── SKILL.md            # 主流程（八步，含坐标与禁止清单）
├── README.md
├── LICENSE             # MIT
└── scripts/
    ├── verify_pdf.py   # PDF 核验（纯标准库）
    ├── win_dialog.py   # 「另存为」弹窗自动确认（纯 ctypes）
    └── cdp_bridge.py   # CDP 直连：cookie 导出 / 静默下载 / 自检
```

## 「另存为」弹窗

WorkBuddy 的内嵌浏览器（宿主 `WorkBuddy-app.exe`）每次下载都会弹系统保存框，
标题显示的是下载 URL 而不是「另存为」，每次都要手点，批量下载时尤其打断节奏。

这是宿主 Electron 层的 `will-download` 行为，改 `Preferences` 或 CDP
`Browser.setDownloadBehavior` 都压不住（实测两者对 browser-mcp 控制的标签无效）。
可行的做法是事后把框点掉：

```bash
# 常驻守护，弹窗出现 0.3 秒内自动点「保存」，文件落到 Downloads
python scripts/win_dialog.py watch --seconds 3600

# 只处理当前已弹出的那个
python scripts/win_dialog.py saveas

# 想顺带把文件名定好（只改文件名，不能带路径，否则会触发「确认另存为」）
python scripts/win_dialog.py saveas --to 论文名.pdf

# 只想关掉不保存
python scripts/win_dialog.py saveas --close

# 排查窗口归属（类名 / 进程 / 标题）
python scripts/win_dialog.py list
```

实测：浏览器点击下载 → 弹框 → 守护进程 `已点击「保存(&S)」` → 文件落盘 `Downloads\browser_mcp_test.pdf`，全程无需人工。

`cdp_bridge.py` 是另一条通道（用浏览器 cookie 直接 HTTP 下载，完全不经下载管线），
适合已知直链的场景；`setdir` 只对被 CDP 直接驱动的 target 生效，对 browser-mcp 无效。

## 前置依赖

1. **浏览器工具** `mcp__browser__*`（官方 Browser Use 插件）。
   插件装好后需**重启会话**才会挂载 MCP 工具。
2. **知网机构登录态**。检索页右上角应显示机构名 + 绿色认证图标。
   学校账号可通过「校外访问」走 fsso 统一认证。

## 用法

自然语言描述需求即可，技能会自动加载：

```text
用 cnki-pdf-download 下载《裁判文书不说理的制度逻辑》，放到桌面的「裁判文书说理」文件夹

按这份清单逐篇下载，归档到桌面「司法裁判释法说理_论文全文」
```

## 核验脚本

```bash
# 单篇核验（尝试解码正文）
python scripts/verify_pdf.py 论文.pdf --text

# 与已知副本比对（判断是否同一篇，最硬的证据）
python scripts/verify_pdf.py 新下载.pdf --ref 已有副本.pdf
```

输出 JSON：`header_ok` / `pages` / `producer` / `created` / `text_streams`（文本流长度指纹）/ `ref.verdict`。

核验原理三类：

| 手段 | 适用 | 原理 |
|---|---|---|
| 文本流指纹 | 知网 TTKN 生成的所有 PDF | 同一篇文章即便不同年份重新生成，解压后各文本流长度逐一相同 |
| CMap 解码 | 内嵌 ToUnicode 表的 PDF | 按 CID→Unicode 表还原中文正文 |
| 页数 + 元数据 | 辅助判据 | `Producer=TTKN`、`CreationDate`、页数与详情页页码区间一致 |

## 实测记录

| 论文 | 页数 | 结果 |
|---|---|---|
| C05 夏克勤《民事裁判文书说理实证调查》 | 23 | 成功，CMap 可解码正文 |
| 范凯文《论裁判理由的独立价值》 | 10 | 成功，无 ToUnicode，指纹比对确证 |
| 教育公平与共同富裕主题 11 篇（E01–E11） | 合计 162 | 全部一次跑通，16.2MB |

首轮探索用了 40+ 次工具调用；按 SKILL.md 流程复跑，单篇 7 步完成；
11 篇批量任务一次跑完，无返工。

## 关键限制

- 视口仅约 674px，下载列在屏幕外，需横向拖动底部滚动条
- 知网按钮只响应坐标点击，DOM 点击必超时
- 每次下载都弹系统「另存为」框，需 `win_dialog.py watch` 自动确认
- 下载过程中会短暂出现 `uuid.tmp`，保存确认后转为正式文件
- 部分老论文用自定义 Type1 子集字体，正文无法解码（不代表文件损坏）

详见 `SKILL.md` 的「禁止清单」。

## 来源

最初由 [@huangziyi003](https://github.com/huangziyi003) 的 Codex 版技能演进而来；
WorkBuddy 版重写了流程（定向检索 → 详情页坐标点击 → 弹窗自动确认 → 指纹核验），
并新增 `win_dialog.py` 与 `cdp_bridge.py`。

## License

MIT，见 LICENSE。
