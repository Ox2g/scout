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
            Text(article.title)
                .font(.title2.bold())
                .textSelection(.enabled)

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
                Text(vm.loadedDocument?.liveSummary ?? article.displaySummary)
                    .font(.body)
                    .textSelection(.enabled)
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
                        renderBlock(block)
                    }
                }
            }
        } else {
            ProgressView("读取文章正文…")
        }
    }

    @ViewBuilder
    private func renderBlock(_ block: MarkdownBlock) -> some View {
        switch block {
        case let .heading(_, level, text):
            Text(text)
                .font(level == 1 ? .title2.bold() : (level == 2 ? .title3.bold() : .headline))
                .padding(.top, 6)
                .textSelection(.enabled)

        case let .paragraph(_, text):
            if let attr = try? AttributedString(markdown: text) {
                Text(attr)
                    .font(.body)
                    .lineSpacing(5)
                    .textSelection(.enabled)
            } else {
                Text(text)
                    .font(.body)
                    .lineSpacing(5)
                    .textSelection(.enabled)
            }

        case let .blockquote(_, text):
            HStack(spacing: 10) {
                Rectangle()
                    .fill(Color.accentColor.opacity(0.5))
                    .frame(width: 3)
                Text(text)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
            .padding(.vertical, 4)

        case let .codeBlock(_, language, code):
            VStack(alignment: .leading, spacing: 4) {
                if !language.isEmpty {
                    Text(language)
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                }
                ScrollView(.horizontal, showsIndicators: true) {
                    Text(code)
                        .font(.system(.callout, design: .monospaced))
                        .textSelection(.enabled)
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(nsColor: .textBackgroundColor))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.secondary.opacity(0.2)))
            .clipShape(RoundedRectangle(cornerRadius: 8))

        case let .listItem(_, bullet, text):
            HStack(alignment: .top, spacing: 8) {
                Text(bullet)
                    .foregroundStyle(.secondary)
                if let attr = try? AttributedString(markdown: text) {
                    Text(attr).textSelection(.enabled)
                } else {
                    Text(text).textSelection(.enabled)
                }
            }

        case let .localImage(res):
            if let url = res.resolvedURL, let nsImage = NSImage(contentsOf: url) {
                Image(nsImage: nsImage)
                    .resizable()
                    .scaledToFit()
                    .frame(maxHeight: 420)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            } else {
                HStack(spacing: 8) {
                    Image(systemName: "photo.badge.exclamationmark")
                        .foregroundStyle(.orange)
                    Text(res.errorMessage ?? "无法定位本地图片：\(res.rawTarget)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(10)
                .background(Color.orange.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

        case let .remoteImage(_, alt, urlString):
            if let url = URL(string: urlString) {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case let .success(image):
                        image
                            .resizable()
                            .scaledToFit()
                            .frame(maxHeight: 420)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                    case .failure:
                        remoteImageFallback(alt: alt, urlString: urlString)
                    case .empty:
                        HStack(spacing: 8) {
                            ProgressView().controlSize(.small)
                            Text("加载远程图片：\(alt.isEmpty ? urlString : alt)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    @unknown default:
                        remoteImageFallback(alt: alt, urlString: urlString)
                    }
                }
            } else {
                remoteImageFallback(alt: alt, urlString: urlString)
            }
        }
    }

    private func remoteImageFallback(alt: String, urlString: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "network.slash")
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(alt.isEmpty ? "远程图片暂不可用" : "远程图片暂不可用（\(alt)）")
                    .font(.caption.weight(.medium))
                Text(urlString)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
        .padding(10)
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: 8))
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
