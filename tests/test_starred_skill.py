import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/scout-wechat-starred-urls/scripts/scout-starred.swift"


@unittest.skipUnless(sys.platform == "darwin", "Apple Vision requires macOS")
class StarredSkill(unittest.TestCase):
    def swift(self, cases):
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(
                ["swift", "-module-cache-path", temp, "-D", "TESTING", "-"],
                input=SCRIPT.read_text() + "\n" + cases, text=True, check=True,
            )

    def test_output(self):
        self.swift(r"""
let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
defer {try? FileManager.default.removeItem(at:file)}
let a = "https://mp.weixin.qq.com/s/first?scene=334"
do {
  let store = try URLFile(file, prior:0)
  try store.append(a)
  precondition((try? String(contentsOf:file, encoding:.utf8)) == a+"\n")
  precondition((try? URLFile(file, prior:1)) == nil)
}
precondition((try? URLFile(file,prior:0)) == nil)
precondition((try? URLFile(file,prior:2)) == nil)
let next = try URLFile(file,prior:1)
precondition((try? next.append("https://mp.weixin.qq.com/s/first")) == nil)
precondition((try? next.append("not a URL")) == nil)
try next.append("https://mp.weixin.qq.com/s/second")
precondition((try? String(contentsOf:file,encoding:.utf8)) == a+"\nhttps://mp.weixin.qq.com/s/second\n")
""")

    def test_mini(self):
        self.swift(r"""
let point = CGPoint(x:120,y:120)
let bounds = CGRect(x:30,y:30,width:300,height:300)
func window(_ pid:Int32,_ name:String,_ frame:CGRect)->[String:Any] {
  [kCGWindowBounds as String:frame.dictionaryRepresentation,kCGWindowOwnerPID as String:pid,
   kCGWindowOwnerName as String:name]
}
let mirror = window(12,"mirror",bounds)
let display = CGRect(x:0,y:0,width:1920,height:1080)
precondition(visibleTarget([window(4,"Dock",display),mirror],point,12,display))
precondition(!visibleTarget([window(5,"alert",bounds),mirror],point,12,display))
precondition(!visibleTarget([],point,12,display))
let ctx = CGContext(data:nil,width:340,height:750,bitsPerComponent:8,bytesPerRow:0,
    space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.setFillColor(CGColor.white)
ctx.fill(CGRect(x:0,y:0,width:340,height:750))
let image = ctx.makeImage()!
precondition(ocrFrame(image)?.width == 680)
precondition(ocrFrame(image.cropping(to:CGRect(x:0,y:0,width:340,height:700))!) == nil)
precondition(!menu(miniMenu(image,[Label(x:287,y:1131,t:"已星标")])))
for delta in [-23,-10,0,10,15,23] {
  let center=196+delta
  let q=chainMask
  let x=chainSlot { x,y in
    let dx=x-center+13, dy=y-613+13
    guard (0..<27).contains(dx) && (0..<27).contains(dy) else {return false}
    return q[dy][dx] || (dy < 3 && dx < 12)
  }
  precondition(x==center*2)
}
precondition(chainSlot {_,_ in true} == nil)
precondition(chainSlot {_,_ in false} == nil)
""")

    def test_recognition(self):
        self.swift(r"""
let boundary = [Label(x:310,y:280,t:"甲乙丙丁戊己庚辛壬癸后续正文")]
precondition(matches("甲乙丙丁五己庚辛九癸…",boundary))
precondition(!matches("甲乙丙丁五己庚八九癸…",boundary))
precondition(matches("甲乙丙插丁戊己庚辛壬癸",boundary))
precondition(matches("甲乙丁戊己庚辛壬癸",boundary))
precondition(!matches("甲乙丁",boundary))
precondition(matches("技术预测：从智能体的 Harness（写取）⋯..",[Label(x:325,y:283,t:"技术预测：从智能体的 Harness（驾驭）工程")]))
precondition(matches("技术预测：从智能体的 Harness（写取）",[Label(x:325,y:283,t:"技术预测：从智能体的 Harness（驾驭）工程")]))
let articleHeading = [Label(x:330,y:280,t:"阿里巴巴 & 蚂蚁 LoongSuite GenAI 可观测语义规范")]
precondition(matches("阿里巴巴 & 蚂蚊 LoongSuite GenAI 可…",articleHeading))
precondition(matches("阿里巴巴 & 蚂蚊 LongSuite GenAI 可…",articleHeading))
precondition(matches("阿里巴巴 & 蚂蚊",articleHeading))
precondition(matches("从等设计生产级 Multi-Agent Harnes…",[Label(x:300,y:280,t:"从零设计生产级 Multi-Agent Harness")]))
precondition(matches("狂搅46.3k Star Claude Code上下文",[Label(x:300,y:280,t:"狂揽46.3k Star Claude Code上下文")]))
precondition(matches("长标题文章第一部分数字1234567890",[Label(x:300,y:280,t:"长标题文章第一部分数字1234567891")]))
for n in 1...1000 { precondition(countArg(["--count", String(n)]) == n) }
for bad in ["", "-1", "0", "1.2", "3x", String(repeating:"9",count:32)] {
    precondition(countArg(["--count", bad]) == nil)
}
precondition(countArg([]) == nil && countArg(["--count","2","more"]) == nil)
let header = Label(x:73,y:194,t:"星标")
let group = Label(x:115,y:296,t:"超过一周未看")
for offset in -10...10 {
    for grouped in [true,false] {
        let y = grouped ? 370 : 282
        let row = Label(x:300,y:y+offset,t:"AI Agent 测评方案…")
        let account = Label(x:180,y:y+31+offset,t:"公众号")
        let screen = [account,header,row] + (grouped ? [group] : [])
        let first = firstRow(screen)!
        precondition(first.y == y)
        precondition(matches(first.title,[Label(x:300,y:281,t:"AI Agent 测评方案及落地实践")]))
        precondition(matches(first.title,[Label(x:300,y:281,t:"AI Agent 测评结果")]))
    }
}
precondition(photoMatches("Claude Code架构层次解析",[Label(x:205,y:771,t:"Claude Code架构层次解折")]))
let lowerTitle = [Label(x:230,y:1010,t:"图中说明"),Label(x:240,y:1090,t:"机器学习，到了下一步")]
precondition(matches("机器学习，到了…", lowerTitle))
precondition(!matches("机器翻译，到了…", lowerTitle))
let photo = [Label(x:280,y:1154,t:"GitHub 17.8k Star"),Label(x:470,y:1151,t:"Al 秒懂设计风格")]
precondition(matches("GitHub 17.8k StarAI秒懂设计风格",photo))
precondition(!matches("无关标题",[Label(x:200,y:710,t:"无关标题")]))
precondition(firstRow([header,group]) == nil)
precondition(firstRow([header,group,Label(x:300,y:482,t:"不能跳过首篇")]) == nil)
precondition(valid("https://mp.weixin.qq.com/s/abc123?scene=334"))
precondition(valid("https://mp.weixin.qq.com/s?__biz=a&mid=b&idx=c&sn=d"))
for bad in ["http://mp.weixin.qq.com/s/abc123","https://mp.weixin.qq.com.bad/s/abc123",
            "https://mp.weixin.qq.com/s?mid=1","https://mp.weixin.qq.com/s/abc/def"] {
    precondition(!valid(bad))
}
""")

    def test_batch(self):
        self.swift(r"""
final class Replay: MirrorDriver {
  var article = 0, stars = 0, scrolls = 0, copies = 0
  var state = "list", failure = ""
  var transitions = Set<String>()
  var output = [String]()
  func read() -> [Label] {
    if failure == "transition" && transitions.insert(state+String(stars)).inserted {
      return [Label(x:340,y:780,t:"提示遮挡")]
    }
    let header = Label(x:73,y:194,t:"星标")
    if state == "jump" { return [header] }
    if state == "list" {
      if failure == "deleted" && article > 0 {
        return [header,Label(x:174,y:313,t:"该内容已被发布者删除"),
          Label(x:115,y:753,t:"超过一周未看"), Label(x:300,y:830,t:"文章标题\(article)…"),
          Label(x:195,y:856,t:"公众号")]
      }
      if failure == "empty" { return [header, Label(x:330,y:700,t:"暂无星标")] }
      return [header,Label(x:110,y:296,t:"超过一周未看"),
        Label(x:300,y:370,t:"文章标题\(article)…"),Label(x:180,y:400,t:"公众号")]
    }
    if failure == "deleted" && article == 0 {
      return [Label(x:49,y:195,t:"<"),Label(x:337,y:477,t:"该内容已被发布者删除")]
    }
    let title = Label(x:280,y:failure == "photo" ? 1150 : 280,t: failure == "wrong" ? "另一篇文章" : "文章标题\(article)全文")
    if state == "article" {return [title]}
    let star = Label(x:287,y:1131,t:failure == "lost" && copies > 0 ? "星标" : "已星标")
    return (failure == "photo" ? [] : [title]) + [star,state == "menu" ? Label(x:78,y:1292,t:"浮窗") : Label(x:391,y:1292,t:"复制链接")]
  }
  func tap(_ x:Int,_ y:Int) {
    switch (x,y) {
    case (300,370),(300,830): state = "article"
    case (620,194): state = "menu"
    case (392,1225): copies += 1; state = "article"
    case (287,1067):
      precondition(output.last?.contains(clip()) == true)
      stars += 1; state = "article"
    case (128,136): scrolls += 1; state = "list"
    case (49,194):
      if failure != "stuck" {article += 1}
      state = "jump"
    default: fatalError("unexpected click")
    }
  }
  func up(){fatalError("expected status bar tap")}
  var ignoreFirstScroll = true
  func roll(){
    if ignoreFirstScroll {ignoreFirstScroll = false;return}
    state = "scrolled"
  }
  func clip()->String{
    if failure == "old" || (failure == "slow" && polls<25) {
      polls += 1
      return "https://mp.weixin.qq.com/s/old"
    }
    return "https://mp.weixin.qq.com/s/test\(copies)?scene=334"
  }
  var polls = 0
  func wait(_ ms:Int){}
  func emit(_ text:String){output.append(text)}
}
for n in 1...12 {
  let m = Replay()
  let done = try! batch(n,m)
  precondition(done == n && m.stars == n && m.scrolls == n && m.copies == n)
}
let transition = Replay()
transition.failure = "transition"
let stable = try! batch(1,transition)
precondition(stable==1 && transition.stars==1)
let slow = Replay()
slow.failure = "slow"
let delayed = try! batch(1,slow)
precondition(delayed == 1)
let deleted = Replay()
deleted.failure = "deleted"
let copied = try! batch(1,deleted)
precondition(copied == 1 && deleted.copies == 1 && deleted.stars == 1 && deleted.article == 2)
precondition(deleted.output.first?.hasPrefix("SKIP") == true)
let photo = Replay()
photo.failure = "photo"
let count = try! batch(2,photo)
precondition(count == 2 && photo.stars == 2)
for cause in ["old","wrong","lost","stuck","empty"] {
  let m = Replay()
  m.failure = cause
  do {
    let done = try batch(3,m)
    precondition(cause == "empty" && done == 0)
  } catch { precondition(cause != "empty") }
  precondition(m.stars == (cause == "stuck" ? 1 : 0))
}
""")

    def test_no_count_no_actions(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                ["swift", "-module-cache-path", temp, str(SCRIPT), "--count", "0"],
                capture_output=True, text=True,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--count", result.stdout + result.stderr)

    def test_vision(self):
        self.swift(r"""
let image = NSImage(size:NSSize(width:680,height:1500))
image.lockFocus()
NSColor.white.setFill()
NSRect(x:0,y:0,width:680,height:1500).fill()
for (x,y,t) in [(45,194,"星标"),(45,296,"超过一周未看"),(140,370,"如何构建一个知识库"),(140,400,"技术公众号")] {
  (t as NSString).draw(at:NSPoint(x:x,y:1500-y-14),withAttributes:[
      .font:NSFont.systemFont(ofSize:22),.foregroundColor:NSColor.black])
}
image.unlockFocus()
let labels = recognize(image.cgImage(forProposedRect:nil,context:nil,hints:nil)!)
guard let row = firstRow(labels),row.title.contains("知识库") else {
  print(labels);exit(1)
}
""")

    def test_project_copy(self):
        source = SCRIPT.parent.parent
        installed = ROOT / ".agents/skills" / source.name
        for path in (SCRIPT, source / "SKILL.md"):
            self.assertEqual(path.read_bytes(), (installed / path.relative_to(source)).read_bytes())

    def test_focus(self):
        self.swift(r"""
final class Fake: FocusControl {
  var events:[String] = []
  var idle = false, mirror = false, already = false, restored = true
  var interrupt = false
  func ready() -> Bool {
    if interrupt && mirror { interrupt = false;return false }
    events.append("idle");defer{idle = true};return idle}
  func pause(){ events.append("pause") }
  func acquire() throws -> Bool {events.append("activate");mirror = true;return !already}
  func release() -> Bool {
    events.append(mirror ? "return" : "respect-switch")
    return restored
  }
}
let f = Fake()
try! withFocus(f){f.events.append("tap")}
precondition(f.events == ["idle","pause","idle","activate","idle","tap","return"])
f.mirror = false
f.interrupt = true
f.events = []
try! withFocus(f){f.events.append("tap")}
precondition(f.events.filter{$0=="tap"}.count == 1 && f.events.filter{$0=="return"}.count == 2)
f.already = true
try! withFocus(f){f.events.append("roll")}
precondition(f.events.last == "roll")
f.already = false
do {try withFocus(f){throw Halt("changed")};fatalError()}catch{}
precondition(f.events.last == "return")
try! withFocus(f){f.mirror = false}
precondition(f.events.last == "respect-switch")
try! withFocus(f,settle:{f.events.append("background")}) {f.events.append("scroll")}
precondition(f.events.suffix(3) == ["scroll","return","background"])
precondition(keyboardReady(0.5, []) && !keyboardReady(0.49, []))
precondition(!keyboardReady(1, [.maskCommand]))
f.restored = false
do {try withFocus(f){};fatalError()}catch{}
""")
