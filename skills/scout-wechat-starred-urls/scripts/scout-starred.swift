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

func matches(_ title: String, _ a: [Label]) -> Bool {
  let parts = a.filter { (235...1200).contains($0.y) }.sorted {
    $0.y == $1.y ? $0.x < $1.x : $0.y < $1.y
  }
  let key = normalized(title)
  return key.count >= 3 && (parts.contains { normalized($0.t).hasPrefix(key) }
    || normalized(parts.map(\.t).joined()).hasPrefix(key))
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
  func tap(_ x:Int, _ y:Int)
  func roll()
  func up()
  func clip() -> String
  func wait(_ ms:Int)
  func emit(_ text:String)
}

struct Halt: Error { let reason:String
  init(_ reason:String){self.reason = reason}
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

func top(_ m:MirrorDriver) throws -> Row? {
  var previous = ""
  for _ in 0...16 {
    let a = m.read()
    guard isList(a) else {throw Halt("未返回星标列表")}
    if a.contains(where: { ["暂无星标","暂无星标内容","暂无星标文章"].contains($0.t) }) {return nil}
    if let row = firstRow(a) {
      // 无分组时先向上滚动，首行稳定后才认为已经到顶。
      if row.y == 370 || previous == row.title {return row}
      previous = row.title
    }
    m.up()
  }
  throw Halt("无法确认列表首篇")
}

func batch(_ count:Int, _ m:MirrorDriver) throws -> Int {
  var row = try top(m)
  var seen = Set<String>()
  for i in 0..<count {
    guard let current = row else {return i}
    let key = current.title
    m.tap(300,current.y)
    m.wait(1650)
    guard matches(key,m.read()) else {throw Halt("文章标题不符")}
    m.tap(620,194)
    var a = m.read()
    guard menu(a),matches(key,a) else {throw Halt("未确认当前文章已星标")}
    if copyX(a) == nil {
      guard has(a,"浮窗",1260,1320) else {throw Halt("未找到工具行")}
      m.roll()
      a = m.read()
    }
    guard let x = copyX(a),menu(a),matches(key,a),
      let slot = [78,183,288,392,497,602].first(where:{abs($0-x)<24})
    else {throw Halt("未定位复制链接")}
    let old = m.clip()
    m.tap(slot,1225)
    var url = ""
    for _ in 0..<20 {
      let value = m.clip()
      if value != old && valid(value) && !seen.contains(value) {url = value; break}
      m.wait(450)
    }
    guard !url.isEmpty else {throw Halt("未同步新的微信文章链接")}
    seen.insert(url)
    m.emit("URL\t\(i+1)\t\(key)\t\(url)")
    a = m.read()
    guard matches(key,a) else {throw Halt("文章已变化")}
    if !menu(a) {
      guard !has(a,"取消",1350,1420) else {throw Halt("菜单状态异常")}
      m.tap(620,194)
      a = m.read()
    }
    guard menu(a),matches(key,a),m.clip()==url else {throw Halt("取消前校验失败")}
    m.tap(287,1067)
    let after = m.read()
    guard matches(key,after) else {throw Halt("取消后无法确认文章")}
    if has(after,"取消",1350,1420) {m.tap(340,1381)}
    m.tap(49,194)
    m.wait(500)
    row = try top(m)
    guard normalized(row?.title ?? "") != normalized(key) else {throw Halt("首篇未变化，取消未确认")}
    m.emit("REMOVED\t\(i+1)")
  }
  return count
}
