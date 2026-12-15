import ScoutCore
import SwiftUI

struct RowHover {
    private var inside = false
    private var pressed = false
    var wantsPreview: Bool { inside && !pressed }

    mutating func enter(_ value: Bool) {
        inside = value
        if !value { pressed = false }
    }

    mutating func press() { pressed = true }
}

struct ArticleSummaryHover: ViewModifier {
    nonisolated static func waitForPointer(entering: Bool) async throws {
        try await Task.sleep(for: .milliseconds(entering ? 150 : 180))
    }

    let article: ArticleRecord
    let vaultRoot: URL
    @ObservedObject var vm: AppViewModel

    @State private var hover = RowHover()
    @State private var isOverPreview = false
    @State private var showsPreview = false
    @State private var manualPreview = false

    private var wantsPreview: Bool { !article.isPendingRetry && (hover.wantsPreview || isOverPreview) }

    func body(content: Content) -> some View {
        content
            .contentShape(Rectangle())
            .onHover { hover.enter($0) }
            .simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { _ in
                hover.press()
                showsPreview = false
            })
            .contextMenu {
                if !article.isPendingRetry {
                    Button("预览概要") {
                        hover.press()
                        showsPreview = false
                        manualPreview = true
                    }
                    Divider()
                }
                ArticleActionsMenu(vm: vm, article: article)
            }
            .popover(isPresented: $manualPreview, arrowEdge: .trailing) {
                SummaryPreview(article: article, vaultRoot: vaultRoot)
            }
            .task(id: wantsPreview && !manualPreview) {
                let shouldShow = wantsPreview && !manualPreview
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
            .anchorPreference(key: PreviewAnchor.self, value: .bounds) { bounds in
                showsPreview ? PreviewAnchor.ValueType(bounds: bounds, article: article,
                    active: hover.wantsPreview, over: $isOverPreview, visible: $showsPreview) : nil
            }
            .onDisappear {
                hover.enter(false)
                manualPreview = false
                isOverPreview = false
                showsPreview = false
            }
    }
}

private struct PreviewAnchor: PreferenceKey {
    struct ValueType {
        let bounds: Anchor<CGRect>
        let article: ArticleRecord
        let active: Bool
        let over: Binding<Bool>
        let visible: Binding<Bool>
    }
    static let defaultValue: ValueType? = nil
    static func reduce(value: inout ValueType?, nextValue: () -> ValueType?) {
        if let next = nextValue(), value == nil || next.active { value = next }
    }
}

extension View {
    func readingPreview(vaultRoot: URL) -> some View {
        overlayPreferenceValue(PreviewAnchor.self) { preview in
            if let preview {
                GeometryReader { proxy in
                    let row = proxy[preview.bounds]
                    SummaryPreview(article: preview.article, vaultRoot: vaultRoot)
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                        .shadow(color: .black.opacity(0.18), radius: 10, y: 4)
                        .onHover { preview.over.wrappedValue = $0 }
                        .onDisappear { preview.over.wrappedValue = false }
                        .onExitCommand { preview.visible.wrappedValue = false }
                        .id(preview.article.id)
                        .offset(x: row.maxX + 6, y: max(6, min(row.minY, proxy.size.height - 470)))
                }
            }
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
