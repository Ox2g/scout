import AppKit
import ScoutCore
import SwiftUI

struct SkillInstallGuideView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var copiedBlockID: String?
    private let guide: Result<[MarkdownBlock], Error>

    init(repoRoot: URL) {
        guide = Result { try SkillInstallGuide.load(repoRoot: repoRoot) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Skill 安装与使用")
                .font(.title2.bold())
                .padding(20)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    switch guide {
                    case let .success(blocks):
                        ForEach(blocks) { block in guideBlock(block) }
                    case .failure:
                        Text("无法加载内置说明。请在 Scout 源码中打开 docs/ops/agent-skills.md。")
                            .foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(20)
            }
            Divider()
            HStack {
                Spacer()
                Button("完成") { dismiss() }
                    .keyboardShortcut(.defaultAction)
                    .keyboardShortcut(.cancelAction)
            }
            .padding(16)
        }
        .frame(width: 660, height: 540)
    }

    @ViewBuilder
    private func guideBlock(_ block: MarkdownBlock) -> some View {
        switch block {
        case let .heading(_, level, text) where level > 1:
            Text(text)
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 6)
        case let .paragraph(_, text), let .blockquote(_, text):
            richText(text)
        case let .listItem(_, bullet, text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(bullet).foregroundStyle(.secondary)
                richText(text)
            }
        case let .codeBlock(id, _, code):
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("终端命令").font(.caption)
                    Spacer()
                    Button(copiedBlockID == id ? "已复制" : "复制命令") {
                        let pasteboard = NSPasteboard.general
                        pasteboard.clearContents()
                        if pasteboard.setString(code, forType: .string) { copiedBlockID = id }
                    }
                }
                Text(code)
                    .font(.system(.callout, design: .monospaced))
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(12)
            .background(.quaternary.opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
        default:
            EmptyView()
        }
    }

    private func richText(_ text: String) -> some View {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let content = (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
        return Text(content).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
    }
}
