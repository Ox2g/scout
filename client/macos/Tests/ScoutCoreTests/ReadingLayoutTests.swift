import XCTest
@testable import ScoutCore

final class ReadingLayoutTests: XCTestCase {
    func testCollapsedPublicationMetadata() {
        let team = "[Societal Impacts](https://www.anthropic.com/research/team/societal-impacts)"
        let category = "[Models](https://www.anthropic.com/news/models)"
        for (raw, display) in [
            ("", ""), ("Authors", " · Authors"), ("Author", " · Author"), ("Topics", " · Topics"),
            ("Team" + team, " · Team " + team),
            ("Team" + team + "Topics", " · Team " + team + " · Topics"),
            ("Category" + category + "Team" + team + "Topics", " · Category " + category + " · Team " + team + " · Topics")
        ] {
            XCTAssertEqual(parse("PublishedDec 2, 2025" + raw),
                [.paragraph(id: "p-1", text: "Published Dec 2, 2025" + display)])
        }
        let prose = "PublishedDec 2, 2025Team members discussed Topics"
        XCTAssertEqual(parse(prose), [.paragraph(id: "p-1", text: prose)])
    }
    func testEmptyHeadingClosersAndLiteralMarkers() {
        for level in 1...6 {
            let marks = String(repeating: "#", count: level)
            XCTAssertTrue(MarkdownLoader.summaryBlocks("\(marks)  ###").isEmpty)
            XCTAssertEqual(parse("```md\n\(marks)\n```"), [
                .codeBlock(id: "code-1", language: "md", code: marks)
            ])
        }
        XCTAssertEqual(parse("### C#"), [.heading(id: "h-1", level: 3, text: "C#")])
        XCTAssertEqual(parse("正文 #"), [.paragraph(id: "p-1", text: "正文 #")])
    }
    private func parse(_ body: String) -> [MarkdownBlock] {
        MarkdownLoader.parseBlocks(body: body, vaultRoot: FileManager.default.temporaryDirectory,
                                   articleRelativePath: "Clippings/sample.md")
    }

    func testEmptyHeadingsDoNotMaskTheArticleTitle() {
        let title = "How AI is transforming work at Anthropic"
        for level in 1...6 {
            let marker = String(repeating: "#", count: level)
            let blocks = parse("\(marker)\n\n# \(title)\n\n正文\n  \(marker)\t\n## 章节")
            XCTAssertEqual(Array(ReadingLayout.bodyBlocks(blocks, title: title)), [
                .paragraph(id: "p-2", text: "正文"),
                .heading(id: "h-3", level: 2, text: "章节")
            ])
        }
    }
    func testReaderOnlySkipsAMatchingLeadingTitle() {
        let title = MarkdownBlock.heading(id: "title", level: 1, text: "案例")
        let section = MarkdownBlock.heading(id: "section", level: 2, text: "案例")
        let blocks = [title, section, title]
        XCTAssertEqual(Array(ReadingLayout.bodyBlocks(blocks, title: "案例")), [section, title])
        XCTAssertEqual(Array(ReadingLayout.bodyBlocks(blocks, title: "其他")), blocks)
        XCTAssertEqual(Array(ReadingLayout.bodyBlocks([section], title: "案例")), [section])
        XCTAssertTrue(ReadingLayout.bodyBlocks([], title: "案例").isEmpty)
    }

    func testReaderShowsObsidianAuthorNamesWithoutLinkSyntax() {
        XCTAssertEqual(ReadingLayout.authorName("[[陈研]]"), "陈研")
        XCTAssertEqual(ReadingLayout.authorName("[[作者/Chen|陈研]]"), "陈研")
        XCTAssertEqual(ReadingLayout.authorName("[[Chen]] 等"), "[[Chen]] 等")
        XCTAssertEqual(ReadingLayout.authorName("李 | 王"), "李 | 王")
    }

    func testSummaryTypographyUsesCardWidthInsteadOfEntireWindow() {
        XCTAssertEqual(ReadingLayout(width: 460).summaryMeasure.fontSize, 15)
        XCTAssertEqual(ReadingLayout(width: 950).summaryMeasure.fontSize, 16)
        XCTAssertEqual(ReadingLayout(width: 1120).summaryMeasure.fontSize, 14)
        XCTAssertEqual(ReadingLayout(width: 1900).summaryMeasure.fontSize, 15)
    }

    func testComparisonActionExplainsSelectionBeforeItIsEnabled() {
        XCTAssertEqual(ComparisonAction(count: 0).title, "概要对比")
        XCTAssertEqual(ComparisonAction(count: 1).title, "再选 1 篇对比")
        XCTAssertEqual(ComparisonAction(count: 4).title, "对比已选 (4)")
        for count in 0...5 {
            XCTAssertEqual(ComparisonAction(count: count).isEnabled, count >= 2)
        }
    }

    func testReadingMeasureIncreasesTypeSizeAndInsetsWithSpace() {
        let compact = ReadingMeasure(width: 320)
        let regular = ReadingMeasure(width: 460)
        let wide = ReadingMeasure(width: 800)
        XCTAssertLessThan(compact.inset, regular.inset)
        XCTAssertLessThan(regular.inset, wide.inset)
        XCTAssertLessThan(compact.fontSize, regular.fontSize)
        XCTAssertLessThan(regular.fontSize, wide.fontSize)
        for width in stride(from: CGFloat(320), through: 1040, by: 8) {
            let measure = ReadingMeasure(width: width)
            let characters = (width - 2 * measure.inset) / measure.fontSize
            XCTAssertTrue((20...70).contains(characters))
        }
    }

    func testComparisonSharesWidthAfterAccountingForGuttersAndGaps() {
        XCTAssertEqual(ComparisonLayout(width: 960, count: 2).cardWidth, 452)
        XCTAssertEqual(ComparisonLayout(width: 1600, count: 3).cardWidth, 509)
        XCTAssertEqual(ComparisonLayout(width: 1944, count: 2).cardWidth, 800)
        XCTAssertEqual(ComparisonLayout(width: 1944, count: 4).cardWidth, 464)
    }

    func testComparisonKeepsReadableCardsForOverflowAndEmptySelection() {
        for count in [0, 1, 2, 10] {
            XCTAssertEqual(ComparisonLayout(width: 320, count: count).cardWidth, 320)
        }
        XCTAssertEqual(ComparisonLayout(width: 820, count: 8).cardWidth, 320)
    }

    func testNarrowReaderKeepsSummaryInlineAndLimitsLineLength() {
        for width: CGFloat in [0, 360, 620, 820, 1080, 1119] {
            let layout = ReadingLayout(width: width)
            XCTAssertNil(layout.summaryWidth)
            XCTAssertEqual(layout.articleWidth, min(width, 960))
        }
    }

    func testWideReaderSplitsOnlyWhenBothPanesFitAndCapsUltrawideLines() {
        for width in stride(from: CGFloat(1120), through: 3500, by: 8) {
            let layout = ReadingLayout(width: width)
            guard let summary = layout.summaryWidth else { return XCTFail("Expected summary alongside article") }
            XCTAssertTrue((680...1040).contains(layout.articleWidth))
            XCTAssertTrue((420...688).contains(summary))
            XCTAssertEqual(layout.articleWidth + summary, min(width, 1728))
        }
    }
}
