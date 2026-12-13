import XCTest
@testable import ScoutCore

final class SummaryMarkdownTests: XCTestCase {
    func testRowExcerptShowsProseWithoutMarkdownSyntaxOrImagePaths() {
        let summary = """
        ### 调研
        ![[Clippings/_resources/测试/样本.png]]
        **参与者**主要用于[阅读](https://example.org)。
        - 占比为 **28%**。
        """
        XCTAssertEqual(MarkdownLoader.summaryExcerpt(summary), "参与者主要用于阅读。 占比为 28%。")
        XCTAssertEqual(MarkdownLoader.summaryExcerpt("![[a.png]]"), "图片概要")
        XCTAssertEqual(MarkdownLoader.summaryExcerpt(nil), "待总结")
    }

    func testLongPlainSummaryBreaksAtSentencesWithoutChangingFactsOrMarkdown() {
        let sentences = [
            "报告分析了研究人员在试点中的科研消息，并收回了 251 份问卷。",
            "其中，阅读学习和写作沟通占比较高，构思研究问题的人数也很多。",
            "受访者估计在没有工具的情况下，完成相同质量的工作需要 1.9 倍时间。",
            "报告强调自评只反映参与者的主观感受，不能直接证明这些工具提高了科研效率。"
        ]
        let plain = sentences.joined()
        let blocks = MarkdownLoader.summaryBlocks(plain)
        XCTAssertGreaterThan(blocks.count, 1)
        let paragraphs = blocks.compactMap { block -> String? in
            if case let .paragraph(_, text) = block { return text }
            return nil
        }
        XCTAssertEqual(paragraphs.joined(), plain)
        XCTAssertTrue(paragraphs.contains { $0.contains("1.9 倍") })
        XCTAssertEqual(MarkdownLoader.summaryBlocks("**\(plain)**").count, 1)
        XCTAssertEqual(MarkdownLoader.summaryBlocks("短讯。后续待定。").count, 1)
    }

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
