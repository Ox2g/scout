import AppKit
import ScoutCore
import SwiftUI

struct MarkdownBlockView: View {
    let block: MarkdownBlock
    var isSummary = false

    @ViewBuilder
    var body: some View {
        switch block {
        case .divider:
            Divider()

        case let .heading(_, level, text):
            markdownText(text)
                .font(level == 1 ? .title2.bold() : (level == 2 ? .title3.bold() : .headline))
                .padding(.top, 6)
                .textSelection(.enabled)

        case let .paragraph(_, text):
            markdownText(text)
                .font(.body)
                .lineSpacing(5)
                .textSelection(.enabled)

        case let .blockquote(_, text):
            HStack(spacing: 10) {
                Rectangle()
                    .fill(Color.accentColor.opacity(0.5))
                    .frame(width: 3)
                markdownText(text)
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
                markdownText(text)
                    .lineSpacing(isSummary ? 3 : 0)
                    .textSelection(.enabled)
            }

        case let .localImage(res):
            if let url = res.resolvedURL, let nsImage = NSImage(contentsOf: url) {
                Image(nsImage: nsImage)
                    .resizable()
                    .scaledToFit()
                    .frame(maxHeight: isSummary ? 220 : 420)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            } else if isSummary {
                imageReference("本地图片暂不可用")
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
            if isSummary {
                imageReference(alt.isEmpty ? "图片尚未保存到本地" : alt)
            } else if let url = URL(string: urlString) {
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

    private func markdownText(_ text: String) -> Text {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        if let attributed = try? AttributedString(markdown: text, options: options) {
            return Text(attributed)
        }
        return Text(text)
    }

    private func imageReference(_ label: String) -> some View {
        Label(label.isEmpty ? "图片" : label, systemImage: "photo")
            .font(.caption)
            .foregroundStyle(.secondary)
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
}
