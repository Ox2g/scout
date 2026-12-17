import AppKit
import ScoutCore
import SwiftUI

struct TierBadge: View {
    let tier: String
    let isManual: Bool

    private var color: Color {
        switch tier {
        case "精读": return .indigo
        case "略读": return .teal
        case "仅需了解": return .secondary
        default: return .orange
        }
    }

    var body: some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(tier)
                .font(.caption.weight(.semibold))
            if isManual {
                Image(systemName: "hand.raised.fill")
                    .font(.caption2)
                    .help("用户手工改档")
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(color.opacity(0.15))
        .foregroundStyle(.primary)
        .clipShape(Capsule())
    }
}

struct ArticleActionsMenu: View {
    @ObservedObject var vm: AppViewModel
    let article: ArticleRecord

    var body: some View {
        Group {
            if article.needsAttention {
                Button("忽略待补") { vm.request(.ignore, article: article) }
            }
            if article.canMarkOriginal {
                Button("标记为本地原创") { vm.request(.original, article: article) }
            }
            if !article.isPendingRetry && article.attentionChoice != nil {
                Button("恢复待补提示") { vm.request(.restore, article: article) }
            }
            if !article.isPendingRetry && article.status != "indexed" { Divider() }
            Button("删除收录…", role: .destructive) { vm.request(.delete, article: article) }
        }
        .disabled(vm.isScanning)
    }
}

struct ArticleDetailView: View {
    @ObservedObject var vm: AppViewModel
    let article: ArticleRecord

    @State private var showingOverrideSheet = false
    @State private var overrideTierSelection: String = "精读"
    @State private var overrideReasonText: String = ""

    var body: some View {
        GeometryReader { proxy in
            let layout = ReadingLayout(width: article.isPendingRetry ? min(proxy.size.width, 760) : proxy.size.width)
            let measure = ReadingMeasure(width: layout.articleWidth)
            HStack(alignment: .top, spacing: 0) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        headerSection
                        if !article.isPendingRetry && layout.summaryWidth == nil {
                            recommendationCard(layout.summaryMeasure)
                        }
                        Divider()
                        documentBodySection
                            .font(.system(size: measure.fontSize))
                    }
                    .padding(measure.inset)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .scrollPosition(id: Binding<Int?>(
                    get: { vm.readingBlock(for: article.id) },
                    set: { vm.rememberBlock($0, for: article.id) }
                ), anchor: .top)
                .frame(width: layout.articleWidth)
                .accessibilityIdentifier("article-reader")

                if let width = layout.summaryWidth {
                    ScrollView {
                        recommendationCard(layout.summaryMeasure)
                            .padding(.horizontal, layout.sidebarInset)
                            .padding(.vertical, measure.inset)
                    }
                    .frame(width: width)
                    .overlay(alignment: .leading) { Divider() }
                    .accessibilityLabel("概要与阅读建议")
                    .accessibilityIdentifier("article-summary-sidebar")
                }
            }
            .id(article.id)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .sheet(isPresented: $showingOverrideSheet) {
            overrideSheet
        }
    }

    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top) {
                Text(article.title)
                    .font(.title.bold())
                    .textSelection(.enabled)
                Spacer()
                Menu("管理") { ArticleActionsMenu(vm: vm, article: article) }
                    .fixedSize()
                    .disabled(vm.isScanning)
            }
            if let status = article.attentionLabel {
                Text(status)
                    .font(.callout.weight(.medium))
                    .foregroundStyle(article.needsAttention ? Color.orange : Color.secondary)
            }

            ArticleTagFlow(spacing: 10) {
                if !article.authors.isEmpty {
                    Label(article.authors.map(ReadingLayout.authorName).joined(separator: "、"), systemImage: "person")
                }
                if let created = article.createdDate {
                    Label("收藏 \(created)", systemImage: "calendar")
                }
                if let published = article.publishedDate, !published.isEmpty {
                    Label("发布 \(published)", systemImage: "clock")
                }
                if let rawURL = vm.loadedDocument?.sourceURL ?? article.sourceURL,
                   let url = URL(string: rawURL) {
                    Link(destination: url) {
                        Label(url.host ?? "打开原文",
                              systemImage: "arrow.up.right.square")
                            .foregroundStyle(Color.accentColor)
                    }
                    .help(rawURL)
                } else {
                    Label(article.sourceDomain, systemImage: "globe")
                }
            }
            .font(.callout)
            .foregroundStyle(.secondary)

            ForEach(Facets.Dimension.allCases, id: \.self) { dimension in
                let labels = article.tags.filter { Facets.shared.dimension($0) == dimension }
                if !labels.isEmpty {
                    HStack(alignment: .top, spacing: 8) {
                        Text(dimension.rawValue).foregroundStyle(.secondary).fixedSize()
                        ArticleTagFlow(spacing: 6) {
                            ForEach(labels, id: \.self) { tag in
                                Button(tag) { vm.toggleTag(tag, exclusive: NSEvent.modifierFlags.contains(.option)) }
                                    .buttonStyle(.plain)
                                    .padding(.horizontal, 7).padding(.vertical, 2)
                                    .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                            }
                        }
                    }.font(.caption)
                }
            }
        }
    }

    private func recommendationCard(_ measure: ReadingMeasure) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Label("中文概要", systemImage: "text.alignleft")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                TierBadge(tier: article.recommendationTier, isManual: article.isManualOverride)
            }
            .padding(.horizontal, measure.inset)
            .padding(.vertical, 14)
            .background(Color.accentColor.opacity(0.045))
            Divider()
            SummaryContent(summary: vm.loadedDocument?.liveSummary ?? article.summary,
                           article: article, vaultRoot: vm.vault.vaultRoot)
                .font(.system(size: measure.fontSize))
                .padding(measure.inset)
                .frame(maxWidth: .infinity, alignment: .leading)
            Divider()
            HStack {
                Text("阅读建议").font(.callout.bold())
                Text("策略 v\(article.policyVersion)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                Spacer()
                Button("改档 / 反馈") {
                    overrideTierSelection = article.recommendationTier == "待总结" ? "略读" : article.recommendationTier
                    overrideReasonText = article.overrideReason
                    showingOverrideSheet = true
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
            .padding(.top, 14)
            .padding(.horizontal, measure.inset)

            if !article.recommendationRationale.isEmpty {
                Text(article.recommendationRationale)
                    .font(.callout)
                    .lineSpacing(4)
                    .textSelection(.enabled)
                    .padding(.horizontal, measure.inset)
                    .padding(.top, 8)
            }
        }
        .padding(.bottom, 16)
        .background(Color(nsColor: .textBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.secondary.opacity(0.2)))
    }

    @ViewBuilder
    private var documentBodySection: some View {
        if let doc = vm.loadedDocument {
            if article.isPendingRetry {
                VStack(alignment: .leading, spacing: 10) {
                    Label("待重试", systemImage: "arrow.clockwise.circle").font(.headline)
                    Text(article.retryReason ?? "尚未取得正文")
                    Text("请在浏览器中确认原文可以打开后，将链接重新交给 Agent 收录。成功后会自动补齐分类、概要和阅读建议。")
                        .foregroundStyle(.secondary)
                }
                .textSelection(.enabled)
            } else if !doc.fileReadable {
                VStack(alignment: .leading, spacing: 12) {
                    Label("本地文件暂不可读", systemImage: "icloud.slash")
                        .font(.headline)
                        .foregroundStyle(.orange)
                    Text(doc.fileError ?? "文件离线或已移动。")
                        .font(.callout)
                    HStack {
                        Button("重新扫描定位") {
                            vm.rescanVault()
                        }
                        .buttonStyle(.borderedProminent)
                        if let raw = doc.sourceURL, let url = URL(string: raw) {
                            Link("打开原始链接", destination: url)
                                .buttonStyle(.bordered)
                        }
                    }
                }
                .padding(16)
                .background(Color.orange.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            } else {
                LazyVStack(alignment: .leading, spacing: 12) {
                    let blocks = ReadingLayout.bodyBlocks(doc.blocks, title: article.title)
                    ForEach(blocks.indices, id: \.self) { index in
                        MarkdownBlockView(block: blocks[index])
                    }
                }
                .scrollTargetLayout()
            }
        } else {
            ProgressView("读取文章正文…")
        }
    }

    private var overrideSheet: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("调整阅读建议")
                .font(.headline)
            Text(article.title)
                .font(.subheadline)
                .foregroundStyle(.secondary)

            Picker("建议档位", selection: $overrideTierSelection) {
                Text("精读").tag("精读")
                Text("略读").tag("略读")
                Text("仅需了解").tag("仅需了解")
            }
            .pickerStyle(.segmented)

            VStack(alignment: .leading, spacing: 6) {
                Text("原因（可选，用于 Agent 自主学习偏好）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                TextField("例如：有可复现实验 / 只是版本快讯无实测", text: $overrideReasonText)
                    .textFieldStyle(.roundedBorder)
            }

            HStack {
                Spacer()
                Button("取消") { showingOverrideSheet = false }
                Button("保存改档") {
                    vm.overrideTier(for: article, newTier: overrideTierSelection, reason: overrideReasonText)
                    showingOverrideSheet = false
                }
                .buttonStyle(.borderedProminent)
            }
        }
        .padding(20)
        .frame(width: 420)
    }
}
