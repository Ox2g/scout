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
