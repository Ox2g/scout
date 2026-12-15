---
name: scout-wechat-starred-urls
description: 在 Mac 上按指定篇数导出微信星标文章链接并取消对应星标。通过 iPhone Mirroring、本机 Vision OCR 和 Swift 固定坐标脚本自动处理首篇。
---

# 微信星标批处理

仅用于用户要求取链接并取消星标的批次。需要明确的正整数篇数 N，无需提供标题。开始前在 iPhone 镜像打开微信「星标」列表，窗口为 340 × 750 点、单倍或双倍缩放。需要 Swift、辅助功能和屏幕录制权限，iPhone 与 Mac 通用剪贴板可用。运行中让脚本使用鼠标和剪贴板。单倍截图放大后用本机 OCR 核对标题，用蓝色实心星标和链条图标核对按钮。操作前检测遮挡，返回时优先点状态栏回顶。脚本等待键盘空闲 500 毫秒，每次点击或滚动前记录当前窗口，短暂激活镜像，随后归还并核对原窗口焦点。若原本就在镜像中则保持原状。OCR、加载和同步等待在后台进行。短暂切换时仍有按键误入镜像的风险，避免连续输入或输入敏感内容。

以本技能目录为工作目录，将 N 替换为篇数，一次启动 [本机脚本](scripts/scout-starred.swift)，等待退出。

```sh
swift scripts/scout-starred.swift --count N
```

导出到新文件时使用以下参数。第一组用 0，输出路径必须不存在。只有上一组全部确认成功后才继续，续写时传入文件已有的准确行数。每次 count 为本组新增篇数。示例为两组各 50 条，第二组须等第一组输出 DONE 50/50 后执行。

```sh
file="$HOME/Downloads/scout-$(date +%Y%m%d-%H%M%S).txt"
swift scripts/scout-starred.swift --count 50 --output "$file" --prior 0
# 核对第一组完成后
swift scripts/scout-starred.swift --count 50 --output "$file" --prior 50
```

脚本独占文件，逐条同步写盘后才取消星标。失败时先核对已写入条目、当前页面和取消状态。若需续跑，按实际行数和剩余篇数调整参数。

所有识别、点击、取链、取消星标和返回均由脚本完成。批内不调用 LLM，不逐篇接管、不上传截图。直接保留标准输出，按序号配对 `URL` 与 `REMOVED`，以 `DONE` 为完成数。`SKIP` 表示微信明确提示该内容已被发布者删除，脚本直接返回并跳过，保留星标且不计入篇数。出现 `STOP` 或非零退出时报告已输出的链接和中断原因，缺少 `REMOVED` 的条目标记为取消未确认，不自动重跑。
