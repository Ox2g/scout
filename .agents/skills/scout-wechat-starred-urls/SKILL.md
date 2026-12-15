---
name: scout-wechat-starred-urls
description: 在 Mac 上按指定篇数导出微信星标文章链接并取消对应星标。通过 iPhone Mirroring、本机 Vision OCR 和 Swift 固定坐标脚本自动处理首篇。
---

# 微信星标批处理

仅用于用户要求取链接并取消星标的批次。需要明确的正整数篇数 N，无需提供标题。开始前在 iPhone 镜像打开微信「星标」列表，窗口为 340 × 750 点、2 倍缩放。需要 Swift、辅助功能和屏幕录制权限，iPhone 与 Mac 通用剪贴板可用。运行中不要切换窗口或使用鼠标、剪贴板。

以本技能目录为工作目录，将 N 替换为篇数，一次启动 [本机脚本](scripts/scout-starred.swift)，等待退出。

```sh
swift scripts/scout-starred.swift --count N
```

所有识别、点击、取链、取消星标和返回均由脚本完成。批内不调用 LLM，不逐篇接管、不上传截图。直接保留标准输出，按序号配对 `URL` 与 `REMOVED`，以 `DONE` 为完成数。出现 `STOP` 或非零退出时报告已输出的链接和中断原因，缺少 `REMOVED` 的条目标记为取消未确认，不自动重跑。
