import ScoutCore
import SwiftUI

struct ArticleSummaryHover: ViewModifier {
    let summary: String?

    @State private var isOverRow = false
    @State private var isOverPreview = false
    @State private var showsPreview = false

    private var wantsPreview: Bool { isOverRow || isOverPreview }

    func body(content: Content) -> some View {
        content
            .contentShape(Rectangle())
            .onHover { isOverRow = $0 }
            .contextMenu {
                Button("预览概要") { showsPreview = true }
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
                SummaryPreview(summary: summary)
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
    let summary: String?

    var body: some View {
        let blocks = MarkdownLoader.summaryBlocks(summary)
        VStack(alignment: .leading, spacing: 8) {
            Text("概要预览")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            if blocks.isEmpty {
                Text("待总结")
                    .foregroundStyle(.secondary)
            } else {
                ViewThatFits(in: .vertical) {
                    markdown(blocks).fixedSize(horizontal: false, vertical: true)
                    ScrollView {
                        markdown(blocks)
                    }
                }
                .frame(maxHeight: 340, alignment: .topLeading)
            }
        }
        .padding(14)
        .frame(width: 400, alignment: .leading)
        .accessibilityIdentifier("article-summary-preview")
        .environment(\.openURL, OpenURLAction { url in
            switch url.scheme?.lowercased() {
            case "http", "https": return .systemAction
            default: return .discarded
            }
        })
    }

    private func markdown(_ blocks: [MarkdownBlock]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(blocks) { block in
                MarkdownBlockView(block: block, loadsImages: false)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
