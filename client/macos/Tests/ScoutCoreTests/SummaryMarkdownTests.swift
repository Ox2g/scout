import XCTest
@testable import ScoutCore

final class SummaryMarkdownTests: XCTestCase {
    func testParsesSavedSummaryAsMarkdownBlocks() {
        let summary = """
        ## 要点
        概要支持 **重点** 和 `代码`。
        1. 第一条
        2. 第二条

        > 证据来自原文

        - 后续阅读
        """

        let blocks = MarkdownLoader.parseBlocks(
            body: summary,
            vaultRoot: FileManager.default.temporaryDirectory,
            articleRelativePath: "Clippings/sample.md"
        )
        XCTAssertEqual(blocks, [
            .heading(id: "h-1", level: 2, text: "要点"),
            .paragraph(id: "p-2", text: "概要支持 **重点** 和 `代码`。"),
            .listItem(id: "oli-3", bullet: "1.", text: "第一条"),
            .listItem(id: "oli-4", bullet: "2.", text: "第二条"),
            .blockquote(id: "q-5", text: "证据来自原文"),
            .listItem(id: "li-6", bullet: "•", text: "后续阅读"),
        ])
    }

    func testMissingOrBlankSummaryHasNoBlocks() {
        XCTAssertTrue(MarkdownLoader.summaryBlocks(nil).isEmpty)
        XCTAssertTrue(MarkdownLoader.summaryBlocks(" \n\t ").isEmpty)
    }

    func testSummaryImageKeepsItsReferenceWithoutResolvingALocalFile() {
        let blocks = MarkdownLoader.summaryBlocks("""
        ![[Clippings/_resources/example.png]]
        ![图示](https://example.org/picture.png)
        """)

        guard blocks.count == 2, case let .localImage(image) = blocks[0] else {
            return XCTFail("概要应该保留图片引用")
        }
        XCTAssertEqual(image.rawTarget, "Clippings/_resources/example.png")
        XCTAssertNil(image.resolvedURL)
        XCTAssertEqual(blocks[1], .remoteImage(id: "rimg-1", alt: "图示", urlString: "https://example.org/picture.png"))
    }
}
