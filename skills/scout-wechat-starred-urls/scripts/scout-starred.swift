import Cocoa
import Vision

struct Label { let x: Int, y: Int, t: String }
struct Row { let title: String, y: Int }

func countArg(_ args: [String]) -> Int? {
  guard args.count == 2, args[0] == "--count", let n = Int(args[1]), n > 0 else { return nil }
  return n
}

func normalized(_ s: String) -> String {
  String(s.lowercased().filter { $0.isLetter || $0.isNumber })
}

func isList(_ a: [Label]) -> Bool {
  a.contains { normalized($0.t) == "星标" && $0.x < 130 && abs($0.y - 194) < 20 }
}

func firstRow(_ a: [Label]) -> Row? {
  guard isList(a) else { return nil }
  let grouped = a.contains { $0.x < 180 && $0.t.contains("超过一周") && abs($0.y - 296) < 20 }
  let y = grouped ? 370 : 282
  let title = a.filter { $0.x >= 138 && abs($0.y - y) <= 14 }
    .sorted { $0.x < $1.x }.map(\.t).joined()
  guard normalized(title).count >= 3,
    a.contains(where: { $0.x >= 138 && abs($0.y - y - 30) <= 14 })
  else { return nil }
  return Row(title: title, y: y)
}

func titleMatches(_ title: String, _ labels: [Label]) -> Bool {
  // Vision 经常混淆英文大写 I 和小写 l。
  func key(_ text: String) -> String {
    normalized(text).replacingOccurrences(of: "al", with: "ai")
  }
  let target = key(title)
  guard target.count >= 3 else { return false }
  let parts = labels.sorted { $0.y < $1.y }
  var lines: [[Label]] = []
  for part in parts {
    if let anchor = lines.last?.first, part.y - anchor.y <= 12 {
      lines[lines.count - 1].append(part)
    } else {
      lines.append([part])
    }
  }
  let text = lines.map { $0.sorted { $0.x < $1.x }.map(\.t).joined() }.joined()
  return key(text).hasPrefix(target)
}

func matches(_ title: String, _ a: [Label]) -> Bool {
  titleMatches(title, a.filter { (235...520).contains($0.y) })
    || titleMatches(title, a.filter { (1120...1180).contains($0.y) })
}

func valid(_ s: String) -> Bool {
  guard let u = URLComponents(string: s), u.scheme == "https", u.host == "mp.weixin.qq.com",
    u.user == nil, u.port == nil, !s.contains(where: { $0.isWhitespace })
  else { return false }
  return (u.path.range(of: "^/s/[A-Za-z0-9_-]+$", options: .regularExpression) != nil)
    || (u.path == "/s"
      && ["__biz", "mid", "idx", "sn"].allSatisfy { key in
        u.queryItems?.contains { $0.name == key && !($0.value ?? "").isEmpty } == true
      })
}

protocol MirrorDriver {
  func read() -> [Label]
  func tap(_ x: Int, _ y: Int)
  func roll()
  func up()
  func clip() -> String
  func wait(_ ms: Int)
  func emit(_ text: String)
}

struct Halt: Error {
  let reason: String
  init(_ reason: String) { self.reason = reason }
}
func has(_ a: [Label], _ t: String, _ lo: Int, _ hi: Int) -> Bool {
  a.contains { $0.y > lo && $0.y < hi && $0.t.contains(t) }
}
func menu(_ a: [Label]) -> Bool {
  a.contains { normalized($0.t) == "已星标" && abs($0.x - 287) < 43 && abs($0.y - 1131) < 25 }
}
func copyX(_ a: [Label]) -> Int? {
  a.first { $0.t.contains("复制链接") && abs($0.y - 1292) < 30 && $0.x > 48 && $0.x < 630 }?.x
}

func top(_ m: MirrorDriver) throws -> Row? {
  var previous = ""
  for _ in 0...16 {
    let a = m.read()
    guard isList(a) else { throw Halt("未返回星标列表") }
    if a.contains(where: { ["暂无星标", "暂无星标内容", "暂无星标文章"].contains($0.t) }) { return nil }
    if let row = firstRow(a) {
      // 无分组时先向上滚动，首行稳定后才认为已经到顶。
      if row.y == 370 || previous == row.title { return row }
      previous = row.title
    }
    m.up()
  }
  throw Halt("无法确认列表首篇")
}

func batch(_ count: Int, _ m: MirrorDriver) throws -> Int {
  var row = try top(m)
  var seen = Set<String>()
  for i in 0..<count {
    guard let current = row else { return i }
    let key = current.title
    m.tap(300, current.y)
    m.wait(1650)
    let article = m.read()
    guard matches(key, article) else { throw Halt("文章标题不符") }
    // 图文标题会被底部菜单遮挡，只在菜单收起时验证。
    let photo = titleMatches(key, article.filter { (1120...1180).contains($0.y) })
    func sameMenu(_ labels: [Label]) -> Bool {
      menu(labels) && (photo || matches(key, labels))
    }
    m.tap(620, 194)
    var a = m.read()
    guard sameMenu(a) else { throw Halt("未确认当前文章已星标") }
    if copyX(a) == nil {
      guard has(a, "浮窗", 1260, 1320) else { throw Halt("未找到工具行") }
      m.roll()
      a = m.read()
    }
    guard let x = copyX(a), sameMenu(a),
      let slot = [78, 183, 288, 392, 497, 602].first(where: { abs($0 - x) < 24 })
    else { throw Halt("未定位复制链接") }
    let old = m.clip()
    m.tap(slot, 1225)
    var url = ""
    for _ in 0..<20 {
      let value = m.clip()
      if value != old && valid(value) && !seen.contains(value) {
        url = value
        break
      }
      m.wait(450)
    }
    guard !url.isEmpty else { throw Halt("未同步新的微信文章链接") }
    seen.insert(url)
    m.emit("URL\t\(i+1)\t\(key)\t\(url)")
    a = m.read()
    if photo && menu(a) {
      guard has(a, "取消", 1350, 1420) else { throw Halt("无法收起菜单") }
      m.tap(340, 1381)
      a = m.read()
    }
    guard matches(key, a) else { throw Halt("文章已变化") }
    if !menu(a) {
      guard !has(a, "取消", 1350, 1420) else { throw Halt("菜单状态异常") }
      m.tap(620, 194)
      a = m.read()
    }
    guard sameMenu(a), m.clip() == url else { throw Halt("取消前校验失败") }
    m.tap(287, 1067)
    let after = m.read()
    guard matches(key, after) else { throw Halt("取消后无法确认文章") }
    if has(after, "取消", 1350, 1420) { m.tap(340, 1381) }
    m.tap(49, 194)
    m.wait(500)
    row = try top(m)
    guard normalized(row?.title ?? "") != normalized(key) else { throw Halt("首篇未变化，取消未确认") }
    m.emit("REMOVED\t\(i+1)")
  }
  return count
}

func stop(_ message: String) -> Never {
  fputs("STOP " + message + "\n", stderr)
  exit(1)
}

func recognize(_ image: CGImage) -> [Label] {
  let req = VNRecognizeTextRequest()
  req.recognitionLanguages = ["zh-Hans", "en-US"]
  req.recognitionLevel = .accurate
  req.usesLanguageCorrection = false
  do { try VNImageRequestHandler(cgImage: image).perform([req]) } catch { stop("本机 OCR 失败") }
  return (req.results ?? []).compactMap { o in
    guard let t = o.topCandidates(1).first?.string else { return nil }
    return Label(x: Int(o.boundingBox.midX * 680), y: Int((1 - o.boundingBox.midY) * 1500), t: t)
  }
}

protocol FocusControl: AnyObject {
  func ready() -> Bool
  func pause()
  func acquire() throws -> Bool
  func release() -> Bool
}

func withFocus(_ focus: FocusControl, _ action: () throws -> Void) throws {
  for _ in 0..<300 {
    guard focus.ready() else {
      focus.pause()
      continue
    }
    let borrowed = try focus.acquire()
    let result = Result { try action() }
    if borrowed && !focus.release() { throw Halt("未能确认原窗口焦点已恢复") }
    return try result.get()
  }
  throw Halt("等待键盘空闲超时")
}

final class MacMirror: MirrorDriver {
  let app: NSRunningApplication
  var r = CGRect.zero
  var id = 0
  init() {
    guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else { stop("需要辅助功能和屏幕录制权限") }
    guard
      let running = NSRunningApplication.runningApplications(
        withBundleIdentifier: "com.apple.ScreenContinuity"
      ).first,
      let bundle = running.bundleURL
    else { stop("请先打开 iPhone 镜像的微信星标列表") }
    app = running
    let cfg = NSWorkspace.OpenConfiguration()
    cfg.activates = true
    NSWorkspace.shared.openApplication(at: bundle, configuration: cfg) { _, _ in }
    RunLoop.main.run(until: Date().addingTimeInterval(0.8))
    (r, id) = window()
    guardWin()
  }
  func window() -> (CGRect, Int) {
    let windows =
      CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]] ?? []
    for w in windows where (w[kCGWindowOwnerPID as String] as? Int32) == app.processIdentifier {
      if let bounds = w[kCGWindowBounds as String] as? NSDictionary,
        let rect = CGRect(dictionaryRepresentation: bounds), rect.width == 340, rect.height == 750,
        let number = w[kCGWindowNumber as String] as? Int
      {
        return (rect, number)
      }
    }
    stop("未找到 340 × 750 点的镜像窗口")
  }
  func guardWin() { guard app.isActive, window() == (r, id) else { stop("镜像窗口变化或失焦") } }
  func wait(_ ms: Int) { usleep(useconds_t(ms * 1000)) }
  func read() -> [Label] {
    guardWin()
    let path = FileManager.default.temporaryDirectory.appendingPathComponent(
      UUID().uuidString + ".png")
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    p.arguments = ["-x", "-o", "-l\(id)", path.path]
    do {
      try p.run()
      p.waitUntilExit()
    } catch { stop("无法截图") }
    let image = NSImage(contentsOf: path)?.cgImage(forProposedRect: nil, context: nil, hints: nil)
    try? FileManager.default.removeItem(at: path)
    guard p.terminationStatus == 0, let image, image.width == 680, image.height == 1500 else {
      stop("需要 680 × 1500 镜像截图")
    }
    return recognize(image)
  }
  func pos(_ x: Int, _ y: Int) -> CGPoint {
    CGPoint(x: r.minX + CGFloat(x) / 2, y: r.minY + CGFloat(y) / 2)
  }
  func mouse(_ type: CGEventType, _ x: Int, _ y: Int) {
    if type != .leftMouseUp { guardWin() }
    CGEvent(
      mouseEventSource: nil, mouseType: type, mouseCursorPosition: pos(x, y), mouseButton: .left)!
      .post(tap: .cghidEventTap)
  }
  func tap(_ x: Int, _ y: Int) {
    mouse(.mouseMoved, x, y)
    wait(90)
    mouse(.leftMouseDown, x, y)
    wait(65)
    mouse(.leftMouseUp, x, y)
    wait(850)
  }
  func roll() {
    mouse(.mouseMoved, 340, 1225)
    wait(180)
    let ds: [Int32] = [
      1, 3, 3, 1, 4, 1, 5, 6, 7, 8, 10, 10, 12, 12, 12, 11, 10, 9, 8, 7, 6, 6, 5, 4, 2, 2, 0,
    ]
    for (i, d) in ds.enumerated() {
      guardWin()
      let e = CGEvent(
        scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2, wheel1: 0, wheel2: -d, wheel3: 0
      )!
      e.location = pos(340, 1225)
      e.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
      e.setIntegerValueField(
        .scrollWheelEventScrollPhase, value: i == 0 ? 1 : i == ds.count - 1 ? 4 : 2)
      e.post(tap: .cghidEventTap)
      wait(5)
    }
    wait(1200)
  }
  func up() {
    mouse(.mouseMoved, 340, 740)
    wait(180)
    for i in 0...60 {
      guardWin()
      let e = CGEvent(
        scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2, wheel1: i == 60 ? 0 : 65,
        wheel2: 0, wheel3: 0)!
      e.location = pos(340, 740)
      e.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
      e.setIntegerValueField(.scrollWheelEventScrollPhase, value: i == 0 ? 1 : i == 60 ? 4 : 2)
      e.post(tap: .cghidEventTap)
      wait(6)
    }
    wait(950)

  }
  func clip() -> String {
    let p = Process()
    let pipe = Pipe()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/pbpaste")
    p.standardOutput = pipe
    do { try p.run() } catch { stop("无法读取剪贴板") }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    guard p.terminationStatus == 0 else { stop("剪贴板读取失败") }
    return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
  }

  func emit(_ text: String) {
    do { try FileHandle.standardOutput.write(contentsOf: Data((text + "\n").utf8)) } catch {
      stop("无法输出结果")
    }
  }
}

#if !TESTING
  guard let requested = countArg(Array(CommandLine.arguments.dropFirst())) else {
    stop("Usage: swift scout-starred.swift --count N (正整数，成功取链后取消星标)")
  }
  let mirror = MacMirror()
  do {
    let done = try batch(requested, mirror)
    mirror.emit("DONE\t\(done)/\(requested)")
  } catch let halt as Halt { stop(halt.reason) }
#endif
