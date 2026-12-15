import ScoutCore
import SwiftUI

struct ArticleSummaryHover: ViewModifier {
    nonisolated static func waitForPointer(entering: Bool) async throws {
        try await Task.sleep(for: .milliseconds(entering ? 150 : 180))
    }

    let article: ArticleRecord
    let vaultRoot: URL
    @ObservedObject var vm: AppViewModel

    @State private var isOverRow = false
    @State private var isOverPreview = false
    @State private var showsPreview = false

    private var wantsPreview: Bool { !article.isPendingRetry && (isOverRow || isOverPreview) }

    func body(content: Content) -> some View {
        content
            .contentShape(Rectangle())
            .onHover { isOverRow = $0 }
            .contextMenu {
                if !article.isPendingRetry {
                    Button("预览概要") { showsPreview = true }
                    Divider()
                }
                ArticleActionsMenu(vm: vm, article: article)
            }
            .task(id: wantsPreview) {
                let shouldShow = wantsPreview
                guard shouldShow != showsPreview else { return }
                // Delay entry when moving between rows and allow crossing into the card.
                do {
                    try await Self.waitForPointer(entering: shouldShow)
                } catch {
                    return
                }
                guard !Task.isCancelled else { return }
                showsPreview = shouldShow
            }
            .popover(isPresented: $showsPreview, arrowEdge: .trailing) {
                SummaryPreview(article: article, vaultRoot: vaultRoot)
                    .onHover { isOverPreview = $0 }
                    .onDisappear { isOverPreview = false }
            }
            .onDisappear {
                isOverRow = false
                isOverPreview = false
                showsPreview = false
            }
    }
}

private struct SummaryPreview: View {
    @State private var contentHeight: CGFloat = 400
    let article: ArticleRecord
    let vaultRoot: URL

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("概要预览")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            ScrollView {
                SummaryContent(summary: article.summary, article: article, vaultRoot: vaultRoot)
                    .onGeometryChange(for: CGFloat.self) { min(400, ceil($0.size.height)) } action: {
                        contentHeight = $0
                    }
            }
            .frame(height: contentHeight)
            .scrollBounceBehavior(.basedOnSize)
        }
        .padding(14)
        .frame(width: 420, alignment: .leading)
        .accessibilityIdentifier("article-summary-preview")
    }
}

struct SummaryContent: View {
    private let blocks: [MarkdownBlock]

    init(summary: String?, article: ArticleRecord, vaultRoot: URL) {
        blocks = MarkdownLoader.summaryBlocks(summary, vaultRoot: vaultRoot, articleRelativePath: article.relativePath)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            if blocks.isEmpty {
                Text("待总结").foregroundStyle(.secondary)
            }
            ForEach(blocks.indices, id: \.self) { index in
                MarkdownBlockView(block: blocks[index], isSummary: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .environment(\.openURL, OpenURLAction { url in
            switch url.scheme?.lowercased() {
            case "http", "https": return .systemAction
            default: return .discarded
            }
        })
    }

}
