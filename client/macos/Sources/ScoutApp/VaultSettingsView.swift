import AppKit
import SwiftUI

struct VaultSettingsView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var path = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("配置 Vault")
                .font(.title2.bold())
            Text("选择 Obsidian 资料库里的 Clippings 文件夹。保存后，Scout 会扫描其中的文章与标签。")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                TextField("Clippings 路径", text: $path)
                    .textFieldStyle(.roundedBorder)
                Button("选择文件夹…", action: chooseDirectory)
            }
            .disabled(vm.isScanning)

            if let message = vm.vaultSettingsError {
                Text(message)
                    .foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack {
                if vm.isScanning {
                    ProgressView("正在扫描…")
                        .controlSize(.small)
                }
                Spacer()
                Button("取消") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                    .disabled(vm.isScanning)
                Button("保存并扫描") {
                    Task {
                        if await vm.configureVault(path: path) { dismiss() }
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || vm.isScanning)
            }
        }
        .padding(24)
        .frame(width: 600)
        .onAppear { path = vm.vault.clippingsDirectory.path }
        .interactiveDismissDisabled(vm.isScanning)
    }

    private func chooseDirectory() {
        let panel = NSOpenPanel()
        panel.title = "选择 Clippings 文件夹"
        panel.prompt = "选择"
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = false
        let expanded = (path as NSString).expandingTildeInPath
        if expanded.hasPrefix("/") {
            panel.directoryURL = URL(fileURLWithPath: expanded, isDirectory: true).deletingLastPathComponent()
        }
        if panel.runModal() == .OK, let directory = panel.url {
            path = directory.path
        }
    }
}
