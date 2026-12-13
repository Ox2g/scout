import ScoutCore
import SwiftUI

struct ArticleSummaryHover: ViewModifier {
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
                    try await Task.sleep(for: .milliseconds(shouldShow ? 450 : 180))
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
    let article: ArticleRecord
    let vaultRoot: URL

    var body: some View {
        let content = SummaryContent(summary: article.summary, article: article, vaultRoot: vaultRoot)
        VStack(alignment: .leading, spacing: 8) {
            Text("概要预览")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            ViewThatFits(in: .vertical) {
                content.fixedSize(horizontal: false, vertical: true)
                ScrollView { content }
            }
            .frame(maxHeight: 400, alignment: .topLeading)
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
