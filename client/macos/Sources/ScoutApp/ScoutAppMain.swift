import AppKit
import ScoutCore
import SwiftUI

struct MainWindowView: View {
    @State private var tagSearch = ""
    @State private var showAllEntities = false
    @AppStorage("Scout.expandedTopics") private var expandedTopics = ""
    @State private var showingTrash = false
    @ObservedObject var vm: AppViewModel

    var body: some View {
        NavigationSplitView {
            sidebarView
                .navigationSplitViewColumnWidth(min: 210, ideal: 240, max: 300)
        } content: {
            articleListView
                .navigationSplitViewColumnWidth(min: 300, ideal: 360, max: 460)
        } detail: {
            ReaderPane(vm: vm)
        }
        .readingPreview(vaultRoot: vm.vault.vaultRoot)
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                let action = ComparisonAction(count: vm.comparableIDs.count)
                Button(action: vm.enterComparison) {
                    Label(action.title, systemImage: "rectangle.split.2x1")
                        .labelStyle(.titleAndIcon)
                }
                .disabled(!action.isEnabled || vm.isComparing)
                .help("勾选列表中至少两篇文章，按列对比概要")
                Button {
                    vm.rescanVault()
                } label: {
                    Label("重新扫描", systemImage: "arrow.clockwise")
                }
                .help("同步手工标签，向 Obsidian 补写缺失的分类和概要，并生成阅读建议")
                .disabled(vm.isScanning)
            }
        }
        .sheet(isPresented: $showingTrash) { TrashView(vm: vm) }
        .sheet(isPresented: $vm.showsVaultSettings) { VaultSettingsView(vm: vm) }
        .alert(item: $vm.confirmation) { request in
            let confirm = { Task { await vm.perform(request.action, on: request.targets) } }
            return Alert(
                title: Text(request.title), message: Text(request.message),
                primaryButton: request.action == .delete
                    ? .destructive(Text("删除收录")) { _ = confirm() }
                    : .default(Text("确认忽略")) { _ = confirm() },
                secondaryButton: .cancel(Text("取消"))
            )
        }
        .sheet(isPresented: $vm.showsSkillInstallGuide) { SkillInstallGuideView(repoRoot: vm.repoRoot) }
        .frame(minWidth: 1080, minHeight: 680)
    }

    private var sidebarView: some View {
        List {
            Section("快捷视图") {
                scopeRow(title: "今天", icon: "sun.max", count: vm.todayCount, scope: .today)
                scopeRow(title: "全部文章", icon: "tray.full", count: vm.allArticles.count, scope: .all)
                scopeRow(title: "待分类", icon: "tag.slash", count: vm.uncategorizedCount, scope: .uncategorized)
                scopeRow(title: "待补资料", icon: "exclamationmark.circle", count: vm.needsAttentionCount, scope: .needsAttention)
                scopeRow(title: "待重试", icon: "arrow.clockwise.circle", count: vm.allArticles.filter(\.isPendingRetry).count, scope: .pendingRetry)
                Button { showingTrash = true } label: {
                    Label("Scout 回收站", systemImage: "trash")
                }
                .buttonStyle(.plain)
                .disabled(vm.isScanning)
            }

            Section("收藏日期") {
                CollectionDateControl(selection: $vm.collectionDateFilter)
            }

            Section("标签筛选") {
                TextField("搜索主题、类型或实体", text: $tagSearch)
                    .textFieldStyle(.roundedBorder)
                Picker("同组匹配", selection: $vm.criteria.matchAllTags) {
                    Text("匹配任一").tag(false)
                    Text("匹配全部").tag(true)
                }.labelsHidden().pickerStyle(.segmented)
            }
            ForEach(Facets.Dimension.allCases, id: \.self) { dimension in
                facetSection(dimension)
            }
        }
        .listStyle(.sidebar)
    }

    @ViewBuilder
    private func facetSection(_ dimension: Facets.Dimension) -> some View {
        let facets = Facets.shared
        let query = tagSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        let items = vm.tags.filter { facets.dimension($0.name) == dimension }
        let roots = items.filter { facets.parent($0.name) == nil }
        let limit = dimension == .entity && !showAllEntities && query.isEmpty ? 6 : roots.count
        Section(dimension.rawValue) {
            ForEach(Array(roots.prefix(limit))) { tag in
                let matches = query.isEmpty || tag.name.localizedCaseInsensitiveContains(query)
                let children = items.filter {
                    facets.parent($0.name) == tag.name && (matches || $0.name.localizedCaseInsensitiveContains(query))
                }
                if !children.isEmpty {
                    DisclosureGroup(isExpanded: expansion(tag.name)) {
                        ForEach(children) { tagRow($0) }
                    } label: { tagRow(tag) }
                } else if matches {
                    tagRow(tag)
                }
            }
            if dimension == .entity && roots.count > 6 && query.isEmpty {
                Button(showAllEntities ? "收起" : "查看更多") { showAllEntities.toggle() }
            }
        }
    }

    private func expansion(_ name: String) -> Binding<Bool> {
        Binding(get: { !tagSearch.isEmpty || expandedTopics.split(separator: "|").contains(Substring(name)) },
                set: { open in
                    var names = Set(expandedTopics.split(separator: "|").map(String.init))
                    if open { names.insert(name) } else { names.remove(name) }
                    expandedTopics = names.sorted().joined(separator: "|")
                })
    }

    private func scopeRow(title: String, icon: String, count: Int, scope: SidebarScope) -> some View {
        let isActive: Bool = switch scope {
        case .today: vm.criteria.scope == .all && vm.collectionDateFilter == .today
        case .all: vm.criteria.scope == .all && vm.collectionDateFilter == .all
        default: vm.criteria.scope == scope
        }
        return Button {
            vm.selectScope(scope)
        } label: {
            HStack {
                Label(title, systemImage: icon)
                Spacer()
                Text("\(count)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(.vertical, 2)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .fontWeight(isActive ? .semibold : .regular)
        .foregroundStyle(isActive ? Color.accentColor : Color.primary)
    }

    private func tagRow(_ tag: TagItem) -> some View {
        let selected = vm.criteria.selectedTagNames.contains(tag.name)
        return Button {
            vm.toggleTag(tag.name)
        } label: {
            HStack {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(selected ? Color.accentColor : Color.secondary)
                Text(tag.name)
                Spacer()
                Text("\(tag.articleCount)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private var articleListView: some View {
        VStack(spacing: 0) {
            VStack(spacing: 8) {
                if !vm.criteria.selectedTagNames.isEmpty {
                    HStack {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack {
                                ForEach(vm.criteria.selectedTagNames.sorted(), id: \.self) { tag in
                                    Button { vm.toggleTag(tag) } label: {
                                        Label(tag, systemImage: "xmark.circle.fill")
                                    }
                                }
                            }
                        }
                        Button("清空") { vm.criteria.selectedTagNames.removeAll() }
                    }.controlSize(.small)
                }
                HStack {
                    Image(systemName: "magnifyingglass")
                        .foregroundStyle(.secondary)
                    TextField("搜索文章标题…", text: $vm.criteria.searchQuery)
                        .textFieldStyle(.plain)
                    if !vm.criteria.searchQuery.isEmpty {
                        Button {
                            vm.criteria.searchQuery = ""
                        } label: {
                            Image(systemName: "xmark.circle.fill")
                                .foregroundStyle(.secondary)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(8)
                .background(Color(nsColor: .textBackgroundColor))
                .clipShape(RoundedRectangle(cornerRadius: 8))

                HStack(spacing: 6) {
                    tierFilterChip(label: "全部", value: nil)
                    tierFilterChip(label: "精读", value: "精读")
                    tierFilterChip(label: "略读", value: "略读")
                    tierFilterChip(label: "仅需了解", value: "仅需了解")
                    Spacer()
                    Text("\(vm.filteredArticles.count) 篇")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                let checked = vm.deleteTargets.count
                let total = vm.filteredArticles.count
                HStack {
                    Button(checked == total && total > 0 ? "取消全选" : "全选当前") { vm.toggleFilteredSelection() }
                        .disabled(total == 0)
                    Button("删除 (\(checked))…", role: .destructive) { vm.requestBatchDelete() }
                        .disabled(checked == 0)
                    Spacer()
                    if vm.criteria.scope == .pendingRetry {
                        Button("清空待重试…", role: .destructive) { vm.requestBatchDelete(allRetries: true) }
                            .disabled(!vm.allArticles.contains(where: \.isPendingRetry))
                    }
                }
                .controlSize(.small)
                .disabled(vm.isScanning)
                if vm.criteria.scope == .needsAttention && !vm.filteredArticles.isEmpty {
                    let count = vm.batchTargets.count
                    HStack {
                        Text(vm.multiSelectedIDs.isEmpty ? "当前筛选" : "当前列表已勾选")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Spacer()
                        Button("批量清除待补 (\(count))…") { vm.requestBatchIgnore() }
                            .controlSize(.small)
                            .disabled(vm.isScanning || count == 0)
                            .help("忽略待补提示，保留收录和文件")
                    }
                }
            }
            .padding(10)

            if let banner = vm.statusBanner {
                HStack {
                    Text(banner).font(.caption)
                    Spacer()
                    Button("关闭") { vm.statusBanner = nil }.font(.caption2)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(Color.accentColor.opacity(0.1))
            }

            if let err = vm.errorMessage {
                Text(err)
                    .font(.caption)
                    .foregroundStyle(.red)
                    .padding(8)
            }

            Divider()

            if vm.filteredArticles.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "doc.text.magnifyingglass")
                        .font(.largeTitle)
                        .foregroundStyle(.secondary)
                    Text(vm.collectionDateFilter == .today && vm.criteria.scope == .all
                         ? "今天暂无收录文章" : "当前筛选条件下没有文章")
                        .foregroundStyle(.secondary)
                    if vm.collectionDateFilter == .today && vm.criteria.scope == .all && !vm.allArticles.isEmpty {
                        Button("查看全部 \(vm.allArticles.count) 篇文章") {
                            vm.selectScope(.all)
                        }
                        .buttonStyle(.bordered)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List(vm.filteredArticles) { article in
                    articleRow(article)
                        .listRowBackground(SelectionBackground(vm: vm, id: article.id))
                }
                .listStyle(.inset)
            }
        }
    }

    private func tierFilterChip(label: String, value: String?) -> some View {
        let active = vm.criteria.tierFilter == value
        return Button(label) {
            vm.criteria.tierFilter = value
        }
        .buttonStyle(.plain)
        .font(.caption2.weight(active ? .semibold : .regular))
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(active ? Color.accentColor.opacity(0.18) : Color.secondary.opacity(0.08))
        .foregroundStyle(active ? Color.accentColor : Color.primary)
        .clipShape(Capsule())
    }

    func articleRow(_ article: ArticleRecord) -> some View {
        let isChecked = vm.multiSelectedIDs.contains(article.id)
        return HStack(alignment: .top, spacing: 8) {
            Button {
                vm.toggleMultiSelect(article.id)
            } label: {
                Image(systemName: isChecked ? "checkmark.square.fill" : "square")
                    .foregroundStyle(isChecked ? Color.accentColor : Color.secondary)
            }
            .buttonStyle(.plain)
            .padding(.top, 6)
            .help(article.isPendingRetry ? "勾选用于批量删除，不参与对比" : "勾选用于对比、删除或清除待补提示")
            .accessibilityLabel("勾选，\(article.title)")
            .accessibilityValue(isChecked ? "已勾选" : "未勾选")

            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .top) {
                    Text(article.title)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(2)
                    Spacer()
                    TierBadge(tier: article.recommendationTier, isManual: article.isManualOverride)
                }

                if let status = article.attentionLabel {
                    Text(status)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(article.needsAttention ? Color.orange : Color.secondary)
                }
                if article.isPendingRetry {
                    Text(verbatim: article.displaySummary)
                        .font(.caption)
                        .lineLimit(2)
                }

                HStack(spacing: 6) {
                    Text(article.sourceDomain)
                    if let created = article.createdDate {
                        Text("· \(created)")
                    }
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(1)

                let labels = article.tags.filter { Facets.shared.dimension($0) != .entity }
                if !labels.isEmpty {
                    HStack(spacing: 4) {
                        ForEach(labels, id: \.self) { tag in
                            Button(tag) { vm.toggleTag(tag) }
                                .buttonStyle(.plain)
                                .font(.caption2)
                                .lineLimit(1)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 4))
                        }
                    }
                }
            }
            .padding(.vertical, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .onTapGesture { vm.selectArticle(article) }
        }
        .modifier(ArticleSummaryHover(article: article, vaultRoot: vm.vault.vaultRoot, vm: vm))
    }

}

private struct SelectionBackground: View {
    let vm: AppViewModel
    let id: String

    var body: some View {
        vm.selectedArticleID == id ? Color.accentColor.opacity(0.12) : Color.clear
    }
}

private struct ReaderPane: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        if vm.isComparing && vm.comparableIDs.count >= 2 {
            ComparisonView(vm: vm)
        } else if let article = vm.selectedArticle {
            ArticleDetailView(vm: vm, article: article)
        } else {
            VStack(spacing: 8) {
                Image(systemName: "book.pages")
                    .font(.largeTitle)
                    .foregroundStyle(.secondary)
                Text("选择一篇文章预览正文，或勾选多篇文章对比概要")
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

@main
struct ScoutDesktopApp: App {
    @StateObject private var vm: AppViewModel

    init() {
        let args = CommandLine.arguments
        func argValue(_ flag: String) -> String? {
            guard let idx = args.firstIndex(of: flag), idx + 1 < args.count else { return nil }
            return args[idx + 1]
        }

        let env = ProcessInfo.processInfo.environment
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        let repoRoot = argValue("--repo").map { URL(fileURLWithPath: $0) }
            ?? env["SCOUT_REPO_ROOT"].map { URL(fileURLWithPath: $0) }
            ?? (Bundle.main.object(forInfoDictionaryKey: "ScoutRepoRoot") as? String).map { URL(fileURLWithPath: $0) }
            ?? cwd

        let explicitVault = argValue("--vault") ?? env["SCOUT_VAULT_ROOT"]
        let explicitDatabase = argValue("--db") ?? env["SCOUT_DB_PATH"]
        let vaultPath = explicitVault ?? argValue("--fallback-vault")
            ?? repoRoot.appendingPathComponent(".runtime-test/acceptance/vault").path
        let dbPath = explicitDatabase ?? argValue("--fallback-db")
            ?? repoRoot.appendingPathComponent(".runtime-test/acceptance/scout.sqlite3").path
        let settingsFile = env["SCOUT_VAULT_SETTINGS"].map { URL(fileURLWithPath: $0) }
            ?? repoRoot.appendingPathComponent("runtime/vault-settings.json")
        let launchVault = VaultSelection(
            clippingsDirectory: URL(fileURLWithPath: vaultPath).appendingPathComponent("Clippings", isDirectory: true),
            databasePath: URL(fileURLWithPath: dbPath).standardizedFileURL.path
        )

        _vm = StateObject(
            wrappedValue: AppViewModel(
                repoRoot: repoRoot,
                launchVault: launchVault,
                vaultSettings: VaultSettings(file: settingsFile),
                useSavedVault: explicitVault == nil && explicitDatabase == nil
            )
        )
    }

    var body: some Scene {
        WindowGroup("Scout 个人阅读筛选") {
            MainWindowView(vm: vm)
                .onAppear {
                    if let icon = ScoutAppIcon.load() {
                        NSApp.applicationIconImage = icon
                    }
                    NSApp.setActivationPolicy(.regular)
                    NSApp.activate(ignoringOtherApps: true)
                }
        }
        .defaultSize(width: 1220, height: 760)
        .commands {
            CommandMenu("资料库") {
                Button("配置 Vault…") { vm.openVaultSettings() }
                    .disabled(vm.isScanning)
            }
            CommandGroup(after: .help) {
                Button("Skill 安装与使用…") { vm.showsSkillInstallGuide = true }
            }
        }
    }
}
