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
  if a.contains(where: { $0.x < 180 && $0.t.contains("超过一周") && abs($0.y - 753) < 18 }) {
    if a.contains(where: { $0.t == "该内容已被发布者删除" && abs($0.y - 313) < 18 }) {
      return rowAt(a, 830)
    }
    guard let card = a.first(where: { $0.x < 320 && abs($0.y - 631) < 14 }),
      normalized(card.t).count >= 3 else { return nil }
    return Row(title: card.t, y: 425)
  }
  let grouped = a.contains { $0.x < 180 && $0.t.contains("超过一周") && abs($0.y - 296) < 20 }
  return rowAt(a, grouped ? 370 : 282)
}

func rowAt(_ a: [Label], _ y: Int) -> Row? {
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
      .replacingOccurrences(of: "从等设计", with: "从零设计")
      .replacingOccurrences(of: "狂搅", with: "狂揽")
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
  let actual = key(text)
  if actual.hasPrefix(target) { return true }
  // 低分辨率列表中长标题允许一个非数字字符误读。
  guard target.count >= 13, actual.count >= target.count else { return false }
  let diff = zip(target,actual).filter { $0 != $1 }
  if title.hasSuffix("…") || title.hasSuffix("..") || title.hasSuffix("⋯") {
    if target.count >= 17 && target.dropLast(2) == actual.prefix(target.count-2)
        && diff.allSatisfy({ !$0.0.isNumber && !$0.1.isNumber }) { return true }
  }
  return diff.count == 1 && !diff[0].0.isNumber && !diff[0].1.isNumber
}

func photoMatches(_ title: String, _ a: [Label]) -> Bool {
  // 封面高度随图片比例变化，按候选标题首行重组，排除上方图片中的文字。
  a.contains { line in
    (750...1250).contains(line.y)
      && titleMatches(title, a.filter { (line.y - 12...line.y + 90).contains($0.y) })
  }
}

func matches(_ title: String, _ a: [Label]) -> Bool {
  titleMatches(title, a.filter { (235...520).contains($0.y) })
    || photoMatches(title, a)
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

final class URLFile {
  private let file: FileHandle
  private var keys = Set<String>()
  private func key(_ url: String) throws -> String {
    guard valid(url), let u = URLComponents(string:url) else { throw Halt("链接无效") }
    if u.path != "/s" { return u.path }
    return ["__biz","mid","idx"].map { name in
      u.queryItems?.first { $0.name == name }?.value ?? ""
    }.joined(separator:"|")
  }

  init(_ path: URL, prior: Int) throws {
    let flags = O_RDWR | O_APPEND | O_NOFOLLOW | O_EXLOCK | O_NONBLOCK
    let fd = open(path.path, flags | (prior == 0 ? O_CREAT | O_EXCL : 0), 0o600)
    guard fd >= 0 else { throw Halt("无法独占打开输出文件，请核对路径与续写参数") }
    file = FileHandle(fileDescriptor:fd,closeOnDealloc:true)
    let data = try file.readToEnd() ?? Data()
    let lines = String(decoding:data,as:UTF8.self).components(separatedBy:"\n")
    guard lines.count-1 == prior, lines.last == "" else { throw Halt("历史行数不匹配") }
    for url in lines.dropLast() { keys.insert(try key(url)) }
    guard keys.count == prior else { throw Halt("历史链接重复") }
  }

  func append(_ url:String) throws {
    guard keys.insert(try key(url)).inserted else { throw Halt("重复文章，保留星标") }
    try file.write(contentsOf:Data((url+"\n").utf8))
    try file.synchronize()
  }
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
  for attempt in 0...16 {
    let a = m.read()
    if !isList(a) && attempt < 5 { m.wait(450); continue }
    guard isList(a) else { throw Halt("未返回星标列表") }
    if a.contains(where: { ["暂无星标", "暂无星标内容", "暂无星标文章"].contains($0.t) }) { return nil }
    if let row = firstRow(a) {
      // 无分组时先向上滚动，首行稳定后才认为已经到顶。
      if row.y != 282 || previous == row.title { return row }
      previous = row.title
    }
    if attempt < 3 {
      m.tap(128,136)
      m.wait(800)
    } else { m.up() }
  }
  throw Halt("无法确认列表首篇")
}

func batch(_ count: Int, _ m: MirrorDriver, output: URLFile? = nil) throws -> Int {
  func settled(_ ready: ([Label]) -> Bool) -> [Label] {
    var a = m.read()
    for _ in 0..<3 {
      if ready(a) { break }
      m.wait(550)
      a = m.read()
    }
    return a
  }
  var row = try top(m)
  var seen = Set<String>()
  var skipped = Set<String>()
  var i = 0
  while i < count {
    guard let current = row else { return i }
    let key = current.title
    guard !skipped.contains(normalized(key)) else { throw Halt("已删除文章仍在首行") }
    m.tap(current.y == 425 ? 165 : 300, current.y)
    m.wait(1650)
    let article = settled { matches(key,$0) }
    if !isList(article),
      article.contains(where: { $0.t == "该内容已被发布者删除" && abs($0.y - 477) < 30 && abs($0.x - 340) < 60 }),
      !article.contains(where: { (235...390).contains($0.y) })
    {
      m.tap(49, 194)
      skipped.insert(normalized(key))
      m.emit("SKIP\t删除\t\(key)")
      row = try top(m)
      continue
    }
    guard matches(key, article) else { throw Halt("文章标题不符") }
    // 图文标题会被底部菜单遮挡，只在菜单收起时验证。
    let photo = photoMatches(key, article)
    func sameMenu(_ labels: [Label]) -> Bool {
      menu(labels) && (photo || matches(key, labels))
    }
    m.tap(620, 194)
    var a = settled(sameMenu)
    guard sameMenu(a) else { throw Halt("未确认当前文章已星标") }
    for _ in 0..<3 {
      if copyX(a) != nil { break }
      guard sameMenu(a), has(a, "浮窗", 1260, 1320) else { throw Halt("未找到工具行") }
      m.roll()
      m.wait(550)
      a = settled { sameMenu($0) && copyX($0) != nil }
    }
    guard let x = copyX(a), sameMenu(a), (49...629).contains(x)
    else { throw Halt("未定位复制链接") }
    let slot = [78,183,288,392,497,602].first { abs($0-x)<8 } ?? x
    let old = m.clip()
    m.tap(slot, 1225)
    var url = ""
    for _ in 0..<38 {
      let value = m.clip()
      if value != old && valid(value) && !seen.contains(value) {
        url = value
        break
      }
      m.wait(450)
    }
    guard !url.isEmpty else { throw Halt("未同步新的微信文章链接") }
    seen.insert(url)
    try output?.append(url)
    m.emit("URL\t\(i+1)\t\(key)\t\(url)")
    a = settled { matches(key,$0) || (photo && menu($0)) }
    if photo && menu(a) {
      guard has(a, "取消", 1350, 1420) else { throw Halt("无法收起菜单") }
      m.tap(340, 1381)
      a = settled { matches(key,$0) }
    }
    guard matches(key, a) else { throw Halt("文章已变化") }
    if !menu(a) {
      guard !has(a, "取消", 1350, 1420) else { throw Halt("菜单状态异常") }
      m.tap(620, 194)
      a = settled(sameMenu)
    }
    guard sameMenu(a), m.clip() == url else { throw Halt("取消前校验失败") }
    m.tap(287, 1067)
    let after = settled { matches(key,$0) }
    guard matches(key, after) else { throw Halt("取消后无法确认文章") }
    if has(after, "取消", 1350, 1420) { m.tap(340, 1381) }
    m.tap(49, 194)
    m.wait(500)
    row = try top(m)
    guard normalized(row?.title ?? "") != normalized(key) else { throw Halt("首篇未变化，取消未确认") }
    m.emit("REMOVED\t\(i+1)")
    i += 1
  }
  return count
}

func stop(_ message: String) -> Never {
  fputs("STOP " + message + "\n", stderr)
  exit(1)
}

func ocrFrame(_ image: CGImage) -> CGImage? {
  if image.width == 680 && image.height == 1500 { return image }
  guard image.width == 340, image.height == 750,
    let ctx = CGContext(data: nil, width: 680, height: 1500, bitsPerComponent: 8,
      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
  ctx.interpolationQuality = .high
  ctx.draw(image, in: CGRect(x: 0, y: 0, width: 680, height: 1500))
  return ctx.makeImage()
}

// 单倍镜像中链条的二值轮廓。中心相对菜单槽位有半个图标以内的偏移。
let chainMask: [[Bool]] = {
  var mask = Array(repeating: Array(repeating: false, count: 27), count: 27)
  let rows = ["18-20","16-21","15-16 22","14-15 22","13-14 22","12-13 22",
    "12 20-21","11-12 19-20","11-12 16 18","12 16","7-8 12 16","6-7 16",
    "5-6 15-16","5-6 14-15","5-6 13-14","5-6 12-13","6 11-12","6-11","8-9"]
  for (i,row) in rows.enumerated() {
    for span in row.split(separator: " ") {
      let ends = span.split(separator: "-").compactMap { Int($0) }
      for x in ends.first!...ends.last! { mask[i+4][x] = true }
    }
  }
  return mask
}()

func chainSlot(_ dark: (Int,Int) -> Bool) -> Int? {
  var best = 46, center: Int?
  search: for candidate in 25...314 {
    var errors = 0
    for y in 0..<27 {
      for x in 0..<27 where dark(candidate+x-13,600+y) != chainMask[y][x] {
        errors += 1
        if errors > 45 { continue search }
      }
    }
    if let center, abs(candidate-center)>4 { return nil }
    if errors < best { best = errors; center = candidate }
  }
  return center.map { $0*2 }
}

func miniMenu(_ image: CGImage, _ labels: [Label]) -> [Label] {
  var out = labels.filter { !($0.y > 1100 && normalized($0.t) == "已星标") }
  guard has(labels,"取消",1350,1420) || labels.contains(where: { abs($0.y-1131)<15 })
  else { return out }
  let bitmap = NSBitmapImageRep(cgImage: image)
  func color(_ x:Int, _ y:Int) -> NSColor? {
    bitmap.colorAt(x:x,y:y)?.usingColorSpace(.deviceRGB)
  }
  // 检查蓝色实心区域，空心星标不能通过。
  let blue = (141...146).flatMap { x in (531...536).compactMap { color(x,$0) } }
    .filter { $0.blueComponent > 0.78 && $0.redComponent < 0.53 && $0.greenComponent > 0.48 }
  guard blue.count >= 30 else { return out }
  out.append(Label(x:287,y:1131,t:"已星标"))
  out.removeAll { (1260...1320).contains($0.y) && $0.t.contains("复制链接") }
  let pixels = (600...626).map { y in (0..<340).map { x in
    (color(x,y)?.redComponent ?? 1) < 0.65
  }}
  if let x = chainSlot({ pixels[$1-600][$0] }) {
    out.append(Label(x:x,y:1292,t:"复制链接"))
  } else if labels.contains(where: { $0.x<115 && abs($0.y-1292)<20 &&
      ["浮窗","浮室","深室"].contains($0.t) }) {
    out.append(Label(x:78,y:1292,t:"浮窗"))
  }
  return out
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

func withFocus(_ focus: FocusControl, settle: () -> Void = {}, _ action: () throws -> Void) throws {
  for _ in 0..<300 {
    guard focus.ready() else {
      focus.pause()
      continue
    }
    let borrowed = try focus.acquire()
    if !focus.ready() {
      if borrowed && !focus.release() { throw Halt("未能确认原窗口焦点已恢复") }
      focus.pause()
      continue
    }
    let result = Result { try action() }
    if borrowed && !focus.release() { throw Halt("未能确认原窗口焦点已恢复") }
    try result.get()
    settle()
    return
  }
  throw Halt("等待键盘空闲超时")
}

func keyboardReady(_ seconds: Double, _ flags: CGEventFlags) -> Bool {
  seconds >= 0.5
    && flags.intersection([
      .maskCommand, .maskAlternate, .maskShift, .maskControl, .maskSecondaryFn,
    ]).isEmpty
}

func visibleTarget(_ windows:[[String:Any]], _ point:CGPoint, _ pid:Int32, _ display:CGRect) -> Bool {
  for w in windows {
    guard let b = w[kCGWindowBounds as String] as? NSDictionary,
      let r = CGRect(dictionaryRepresentation:b), r.contains(point) else { continue }
    if w[kCGWindowOwnerName as String] as? String == "Dock" && r == display { continue }
    if (w[kCGWindowLayer as String] as? Int ?? 0) >= 1000 { continue }
    return w[kCGWindowOwnerPID as String] as? Int32 == pid
  }
  return false
}

final class MacMirror: MirrorDriver, FocusControl {
  let app: NSRunningApplication
  var r = CGRect.zero
  var id = 0
  private var previous: NSRunningApplication?
  private var savedWindow: AXUIElement?
  private var started: Double = 0
  private var now: Double { ProcessInfo.processInfo.systemUptime }
  private var front: NSRunningApplication? { NSWorkspace.shared.frontmostApplication }
  init() {
    guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else { stop("需要辅助功能和屏幕录制权限") }
    guard
      let running = NSRunningApplication.runningApplications(
        withBundleIdentifier: "com.apple.ScreenContinuity"
      ).first
    else { stop("请先打开 iPhone 镜像的微信星标列表") }
    app = running
    guard let window = window() else { stop("未找到 340 × 750 点的镜像窗口") }
    (r, id) = window
  }
  func ready() -> Bool {
    let idle =
      [CGEventType.keyDown, .keyUp, .flagsChanged].map {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: $0)
      }.min() ?? 0
    return keyboardReady(idle, CGEventSource.flagsState(.combinedSessionState))
  }
  func pause() { wait(50) }
  private func focused(_ target: NSRunningApplication) -> AXUIElement? {
    let element = AXUIElementCreateApplication(target.processIdentifier)
    AXUIElementSetMessagingTimeout(element, 0.2)
    var value: CFTypeRef?
    guard
      AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute as CFString, &value)
        == .success,
      let value, CFGetTypeID(value) == AXUIElementGetTypeID()
    else { return nil }
    return (value as! AXUIElement)
  }
  private func activate(_ target: NSRunningApplication) -> Bool {
    guard let url = target.bundleURL else { return false }
    let cfg = NSWorkspace.OpenConfiguration()
    cfg.activates = true
    NSWorkspace.shared.openApplication(at: url, configuration: cfg) { _, _ in }
    for _ in 0..<150 {
      RunLoop.main.run(until: Date().addingTimeInterval(0.005))
      if front?.processIdentifier == target.processIdentifier { return true }
    }
    return false
  }
  func acquire() throws -> Bool {
    guard let current = front, unchanged else { throw Halt("镜像窗口已变化") }
    if current.processIdentifier == app.processIdentifier { return false }
    guard let original = focused(current), current.isActive, ready() else {
      throw Halt("未确认当前窗口或键盘正在使用")
    }
    previous = current
    savedWindow = original
    guard activate(app) else { throw Halt("镜像激活失败") }
    started = now
    wait(110)
    return true
  }
  func release() -> Bool {
    guard let previous, let savedWindow else { return false }
    if front?.processIdentifier == app.processIdentifier {
      guard activate(previous) else { return false }
    }
    let duration = Int((now - started) * 1000)
    wait(180)
    guard front?.processIdentifier == previous.processIdentifier else { return false }
    for _ in 0..<20 {
      if let restored = focused(previous), CFEqual(restored, savedWindow) {
        fputs("FOCUS \(duration) ms restored\n", stderr)
        return true
      }
      wait(10)
    }
    return false
  }
  private var unchanged: Bool {
    guard let current = window() else { return false }
    return current == (r, id)
  }
  private func perform(_ ms: Int, _ body: () throws -> Void) {
    do {
      try withFocus(self, settle: { self.wait(ms) }) {
        try body()
        self.wait(95)
      }
    } catch let e as Halt { stop(e.reason) } catch { stop("焦点切换失败") }
  }
  func window() -> (CGRect, Int)? {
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
    return nil
  }
  func guardWin() throws { guard app.isActive, unchanged else { throw Halt("镜像窗口变化或失焦") } }
  func wait(_ ms: Int) { RunLoop.main.run(until: Date().addingTimeInterval(Double(ms) / 1000)) }
  func read() -> [Label] {
    guard unchanged else { stop("镜像窗口变化") }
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
    guard p.terminationStatus == 0, let image, let frame = ocrFrame(image) else {
      stop("需要 340 × 750 或 680 × 1500 镜像截图")
    }
    let labels = recognize(frame)
    return image.width == 340 ? miniMenu(image, labels) : labels
  }
  func pos(_ x: Int, _ y: Int) -> CGPoint {
    CGPoint(x: r.minX + CGFloat(x) / 2, y: r.minY + CGFloat(y) / 2)
  }
  func mouse(_ type: CGEventType, _ x: Int, _ y: Int) throws {
    if type != .leftMouseUp {
      try guardWin()
      let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly,0) as? [[String:Any]] ?? []
      guard visibleTarget(windows,pos(x,y),app.processIdentifier,CGDisplayBounds(CGMainDisplayID()))
      else { throw Halt("目标被遮挡") }
    }
    CGEvent(
      mouseEventSource: nil, mouseType: type, mouseCursorPosition: pos(x, y), mouseButton: .left)!
      .post(tap: .cghidEventTap)
  }
  func tap(_ x: Int, _ y: Int) {
    perform(850) {
      try mouse(.mouseMoved, x, y)
      wait(35)
      try mouse(.leftMouseDown, x, y)
      wait(50)
      try mouse(.leftMouseUp, x, y)
    }
  }
  func roll() {
    perform(1200) {
      try mouse(.mouseMoved, 340, 1225)
      wait(60)
      let ds: [Int32] = [
        1, 3, 3, 1, 4, 1, 5, 6, 7, 8, 10, 10, 12, 12, 12, 11, 10, 9, 8, 7, 6, 6, 5, 4, 2, 2, 0,
      ]
      for (i, d) in ds.enumerated() {
        try guardWin()
        let e = CGEvent(
          scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2, wheel1: 0, wheel2: -d,
          wheel3: 0
        )!
        e.location = pos(340, 1225)
        e.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
        e.setIntegerValueField(
          .scrollWheelEventScrollPhase, value: i == 0 ? 1 : i == ds.count - 1 ? 4 : 2)
        e.post(tap: .cghidEventTap)
        wait(5)
      }
    }
  }
  func up() {
    perform(950) {
      try mouse(.mouseMoved, 340, 740)
      wait(60)
      for i in 0...60 {
        try guardWin()
        let e = CGEvent(
          scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2, wheel1: i == 60 ? 0 : 65,
          wheel2: 0, wheel3: 0)!
        e.location = pos(340, 740)
        e.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
        e.setIntegerValueField(.scrollWheelEventScrollPhase, value: i == 0 ? 1 : i == 60 ? 4 : 2)
        e.post(tap: .cghidEventTap)
        wait(6)
      }
    }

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
  let args = Array(CommandLine.arguments.dropFirst())
  guard let requested = countArg(Array(args.prefix(2))),
    args.count == 2 || (args.count == 6 && args[2] == "--output" && args[4] == "--prior"
      && (Int(args[5]) ?? -1) >= 0) else {
    stop("Usage: swift scout-starred.swift --count N (正整数，成功取链后取消星标)")
  }
  let mirror = MacMirror()
  do {
    let output = args.count == 6 ? try URLFile(URL(fileURLWithPath:args[3]),prior:Int(args[5])!) : nil
    let done = try batch(requested, mirror, output:output)
    mirror.emit("DONE\t\(done)/\(requested)")
  } catch let halt as Halt { stop(halt.reason) }
    catch { stop("无法读取或同步输出文件") }
#endif
