import ScoutCore
import SwiftUI

struct ComparisonView: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Text("概要对比")
                    .font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                Text("\(vm.comparisonCards.count) 篇")
                    .font(.callout.weight(.medium).monospacedDigit())
                    .foregroundStyle(.secondary)
                Spacer()
                Button("清空已选") {
                    vm.multiSelectedIDs.removeAll()
                    vm.isComparing = false
                }
                Button("退出对比") {
                    vm.isComparing = false
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.cancelAction)
            }
            .padding([.top, .horizontal], 20)

            GeometryReader { proxy in
                let cards = vm.comparisonCards
                let layout = ComparisonLayout(width: proxy.size.width, count: cards.count)
                ScrollView(.horizontal) {
                    HStack(alignment: .top, spacing: layout.spacing) {
                        ForEach(cards) { card in
                            ComparisonCardView(card: card, vaultRoot: vm.vault.vaultRoot, width: layout.cardWidth) {
                                vm.jumpFromComparison(to: card.article)
                            }
                        }
                    }
                    .padding(.horizontal, layout.inset)
                    .padding(.bottom, layout.inset)
                    .frame(minWidth: proxy.size.width, minHeight: proxy.size.height, alignment: .top)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

private struct ComparisonCardView: View {
    let card: ComparisonCard
    let vaultRoot: URL
    let width: CGFloat
    let onOpenDetail: () -> Void

    @State private var showsRationale = false

    var body: some View {
        let measure = ReadingMeasure(width: width)
        VStack(alignment: .leading, spacing: 0) {
            header
                .padding(measure.inset)
                .background(Color.accentColor.opacity(0.045))
            Divider()

            summary
                .font(.system(size: measure.fontSize))
                .padding(measure.inset)

            Divider()
            actions
                .padding(.horizontal, measure.inset)
                .padding(.vertical, 12)
        }
        .frame(width: width, alignment: .topLeading)
        .background(Color(nsColor: .textBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.secondary.opacity(0.2), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(String(format: "%02d", card.position))
                    .font(.callout.bold().monospacedDigit())
                    .foregroundStyle(Color.accentColor)
                Text(card.article.sourceDomain)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                    .help(card.article.sourceDomain)
                Spacer(minLength: 0)
                TierBadge(tier: card.article.recommendationTier, isManual: card.article.isManualOverride)
                    .fixedSize()
            }
            Text(card.article.title)
                .font(.title3.bold())
                .lineLimit(2, reservesSpace: true)
                .help(card.article.title)
                .textSelection(.enabled)
            HStack(spacing: 10) {
                if let created = card.article.createdDate {
                    Text(created).monospacedDigit().fixedSize()
                }
                let tags = card.article.tags.joined(separator: " · ")
                Label(tags.isEmpty ? "待分类" : tags, systemImage: "tag")
                    .lineLimit(1)
                    .help(tags)
            }
            .font(.subheadline)
            .foregroundStyle(.secondary)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder
    private var summary: some View {
        if card.isSummaryMissing {
            Label("待总结（缺少已保存概要）", systemImage: "exclamationmark.triangle")
                .font(.callout)
                .foregroundStyle(.secondary)
        } else {
            let content = SummaryContent(summary: card.displaySummary, article: card.article, vaultRoot: vaultRoot)
            ViewThatFits(in: .vertical) {
                content.fixedSize(horizontal: false, vertical: true)
                ScrollView { content }
            }
        }
    }

    private var actions: some View {
        HStack(spacing: 12) {
            Button(action: onOpenDetail) {
                Label("查看详情", systemImage: "book")
            }
            .buttonStyle(.link)
            if let raw = card.article.sourceURL, let url = URL(string: raw) {
                Link(destination: url) { Label("原文", systemImage: "arrow.up.right") }
            }
            Spacer(minLength: 0)
            if !card.article.recommendationRationale.isEmpty {
                Button { showsRationale.toggle() } label: {
                    Label("推荐理由", systemImage: "info.circle")
                }
                .buttonStyle(.borderless)
                .popover(isPresented: $showsRationale) {
                    Text(card.article.recommendationRationale)
                        .lineSpacing(4)
                        .textSelection(.enabled)
                        .padding(16)
                        .frame(width: 300, alignment: .leading)
                }
            }
        }
        .font(.callout)
        .fixedSize(horizontal: false, vertical: true)
    }
}
