import ScoutCore
import SwiftUI

struct ComparisonView: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("多篇概要对比（\(vm.comparisonCards.count) 篇）")
                        .font(.title3.bold())
                    Text("仅展示已保存概要，保留当前筛选条件；点击任一篇可回到原文详情。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("清空已选") {
                    vm.multiSelectedIDs.removeAll()
                    vm.isComparing = false
                }
                Button("退出对比") {
                    vm.isComparing = false
                }
                .buttonStyle(.borderedProminent)
            }
            .padding([.top, .horizontal], 20)

            Divider()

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
                    .frame(minWidth: proxy.size.width, alignment: .top)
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

    private var previewTags: [String] {
        Array(card.article.tags.prefix(4))
    }

    var body: some View {
        let measure = ReadingMeasure(width: width)
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                Text(card.article.title)
                    .font(.headline)
                    .lineLimit(3)
                Spacer()
                TierBadge(tier: card.article.recommendationTier, isManual: card.article.isManualOverride)
            }

            HStack(spacing: 8) {
                Text(card.article.sourceDomain)
                if let created = card.article.createdDate {
                    Text("· \(created)")
                }
            }
            .font(.caption)
            .foregroundStyle(.secondary)

            if !previewTags.isEmpty {
                HStack(spacing: 4) {
                    ForEach(previewTags, id: \.self) { tag in
                        Text(tag)
                            .font(.caption2)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.accentColor.opacity(0.12))
                            .clipShape(RoundedRectangle(cornerRadius: 4))
                    }
                }
            }

            Divider()

            if card.isSummaryMissing {
                Label("待总结（缺少已保存概要）", systemImage: "exclamationmark.triangle")
                    .font(.callout)
                    .foregroundStyle(.orange)
            } else {
                let summary = SummaryContent(summary: card.displaySummary, article: card.article, vaultRoot: vaultRoot)
                ViewThatFits(in: .vertical) {
                    summary.fixedSize(horizontal: false, vertical: true)
                    ScrollView { summary }
                }
                .font(.system(size: measure.fontSize))
            }

            if !card.article.recommendationRationale.isEmpty {
                Text("推荐理由：\(card.article.recommendationRationale)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(4)
            }

            HStack {
                Button("查看原文详情", action: onOpenDetail)
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)

                if let raw = card.article.sourceURL, let url = URL(string: raw) {
                    Link("原文链接", destination: url)
                        .font(.caption)
                }
            }
        }
        .padding(measure.inset)
        .frame(width: width, alignment: .topLeading)
        .background(Color(nsColor: .controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.secondary.opacity(0.2), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}
