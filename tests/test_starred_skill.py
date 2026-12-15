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

    def test_recognition(self):
        self.swift(r"""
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
        precondition(!matches(first.title,[Label(x:300,y:281,t:"AI Agent 测评结果")]))
    }
}
precondition(firstRow([header,group]) == nil)
precondition(firstRow([header,group,Label(x:300,y:482,t:"不能跳过首篇")]) == nil)
precondition(valid("https://mp.weixin.qq.com/s/abc123?scene=334"))
precondition(valid("https://mp.weixin.qq.com/s?__biz=a&mid=b&idx=c&sn=d"))
for bad in ["http://mp.weixin.qq.com/s/abc123","https://mp.weixin.qq.com.bad/s/abc123",
            "https://mp.weixin.qq.com/s?mid=1","https://mp.weixin.qq.com/s/abc/def"] {
    precondition(!valid(bad))
}
""")
