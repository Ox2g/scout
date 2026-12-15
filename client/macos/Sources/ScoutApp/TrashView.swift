import SwiftUI

struct TrashEntry: Identifiable, Decodable {
    let id, title, path, date: String
    let count: Int
}

enum TrashAction: String { case recover, purge }

enum TrashError: LocalizedError {
    case unavailable, changed
    var errorDescription: String? {
        switch self {
        case .unavailable: return "暂时无法读取回收站，请确认资料库可用。"
        case .changed: return "操作未全部完成。请检查同名文件、索引冲突、文件变化或资料库权限。"
        }
    }
}

struct TrashView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var items: [TrashEntry] = []
    @State private var busy = true
    @State private var error: String?
    @State private var confirming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Scout 回收站").font(.title2.bold())
            Text("仅管理当前索引登记的文件。恢复到原位置，不覆盖同名文件。阅读记录不会恢复。")
                .foregroundStyle(.secondary)
            if let error { Text(error).foregroundStyle(.red) }
            List(items) { item in
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(item.title).font(.headline)
                        Text(item.path).lineLimit(1).truncationMode(.middle).help(item.path)
                        Text("\(item.count) 个文件 · \(item.date)").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("恢复") { Task { await update(.recover, ids: [item.id]) } }
                        .buttonStyle(.bordered)
                }
                .padding(.vertical, 5)
            }
            .overlay {
                if busy { ProgressView() }
                else if items.isEmpty && error == nil { Text("回收站为空").foregroundStyle(.secondary) }
            }
            HStack {
                Button("清空回收站…", role: .destructive) { confirming = true }
                    .disabled(items.isEmpty)
                Button("刷新") { Task { await update() } }
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .disabled(busy)
        .interactiveDismissDisabled(busy)
        .padding(20)
        .frame(width: 620, height: 480)
        .task { await update() }
        .alert("永久删除这 \(items.count) 项回收文件？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("永久删除", role: .destructive) {
                let ids = items.map(\.id)
                Task { await update(.purge, ids: ids) }
            }
        } message: {
            Text("将永久删除上述 \(items.reduce(0) { $0 + $1.count }) 个文件，同步设备也会受影响。此操作无法撤销。")
        }
    }

    private func update(_ action: TrashAction? = nil, ids: [String] = []) async {
        busy = true
        defer { busy = false }
        error = nil
        if let action {
            do { try await vm.manageTrash(action, ids: ids) }
            catch { self.error = error.localizedDescription }
        }
        do { items = try await vm.trashEntries() }
        catch {
            items = []
            self.error = error.localizedDescription
        }
    }
}
