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
        .foregroundStyle(color)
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
            if article.attentionChoice != nil {
                Button("恢复待补提示") { vm.request(.restore, article: article) }
            }
            if article.status != "indexed" { Divider() }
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
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                headerSection
                recommendationCard
                Divider()
                documentBodySection
            }
            .padding(24)
            .frame(maxWidth: 820, alignment: .leading)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .sheet(isPresented: $showingOverrideSheet) {
            overrideSheet
        }
    }

    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top) {
                Text(article.title)
                    .font(.title2.bold())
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

            HStack(spacing: 12) {
                if !article.authors.isEmpty {
                    Label(article.authors.joined(separator: ", "), systemImage: "person")
                }
                if let created = article.createdDate {
                    Label("收藏 \(created)", systemImage: "calendar")
                }
                if let published = article.publishedDate, !published.isEmpty {
                    Label("发布 \(published)", systemImage: "clock")
                }
                Label(article.sourceDomain, systemImage: "globe")
            }
            .font(.caption)
            .foregroundStyle(.secondary)

            if let rawURL = vm.loadedDocument?.sourceURL ?? article.sourceURL,
               let url = URL(string: rawURL) {
                Link(destination: url) {
                    Label(rawURL, systemImage: "arrow.up.right.square")
                        .font(.caption)
                        .lineLimit(1)
                }
            }

            if !article.tags.isEmpty {
                HStack(spacing: 6) {
                    ForEach(article.tags, id: \.self) { tag in
                        Text(tag)
                            .font(.caption2)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(Color.accentColor.opacity(0.12))
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                    }
                }
            }
        }
    }

    private var recommendationCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TierBadge(tier: article.recommendationTier, isManual: article.isManualOverride)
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

            if !article.recommendationRationale.isEmpty {
                Text(article.recommendationRationale)
                    .font(.callout)
                    .foregroundStyle(.primary)
            }

            VStack(alignment: .leading, spacing: 4) {
                Text("中文概要")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                SummaryContent(summary: vm.loadedDocument?.liveSummary ?? article.summary,
                               article: article, vaultRoot: vm.vault.vaultRoot)
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(nsColor: .controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
        .padding(14)
        .background(Color(nsColor: .windowBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(Color.secondary.opacity(0.2), lineWidth: 1)
        )
    }

    @ViewBuilder
    private var documentBodySection: some View {
        if let doc = vm.loadedDocument {
            if !doc.fileReadable {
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
                    ForEach(doc.blocks) { block in
                        MarkdownBlockView(block: block)
                    }
                }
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
