import ScoutCore
import SwiftUI

struct CollectionDateControl: View {
    @Binding var selection: CollectionDateFilter
    @State private var showsCustomRange = false
    private let presets: [CollectionDateFilter] = [.all, .today, .last7Days, .last30Days]

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Menu {
                ForEach(presets, id: \.title) { preset in
                    Button { selection = preset } label: {
                        if selection == preset {
                            Label(preset.title, systemImage: "checkmark")
                        } else {
                            Text(preset.title)
                        }
                    }
                }
                Divider()
                Button("自定义区间…") { showsCustomRange = true }
            } label: {
                Label(selection.title, systemImage: "calendar")
            }
            .accessibilityLabel("收藏日期")
            .accessibilityValue(selection.title)
            .frame(maxWidth: .infinity, alignment: .leading)
            if case let .custom(start, end) = selection {
                Text("\(FilterEngine.todayDateString(date: start)) 至 \(FilterEngine.todayDateString(date: end))")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 2)
        .sheet(isPresented: $showsCustomRange) {
            CollectionDateRangeSheet(selection: $selection)
        }
    }
}

private extension CollectionDateFilter {
    var title: String {
        switch self {
        case .all: return "不限时间"
        case .today: return "今天"
        case .last7Days: return "最近 7 天"
        case .last30Days: return "最近 30 天"
        case .custom: return "自定义区间"
        }
    }
}

private struct CollectionDateRangeSheet: View {
    @Binding var selection: CollectionDateFilter
    @Environment(\.dismiss) private var dismiss
    @State private var start: Date
    @State private var end: Date

    init(selection: Binding<CollectionDateFilter>) {
        _selection = selection
        if case let .custom(start, end) = selection.wrappedValue {
            _start = State(initialValue: start)
            _end = State(initialValue: end)
        } else {
            let today = Date()
            _start = State(initialValue: Calendar.current.date(byAdding: .day, value: -6, to: today) ?? today)
            _end = State(initialValue: today)
        }
    }

    var body: some View {
        let range = CollectionDateFilter.customRange(start: start, end: end)
        VStack(alignment: .leading, spacing: 16) {
            Text("自定义收藏日期").font(.title2.bold())
            Form {
                DatePicker("开始日期", selection: $start, displayedComponents: .date)
                DatePicker("结束日期", selection: $end, displayedComponents: .date)
            }
            .datePickerStyle(.compact)
            if range == nil {
                Text("结束日期须在开始日期当天或之后。")
                    .font(.callout)
                    .foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("应用") {
                    guard let range else { return }
                    selection = range
                    dismiss()
                }
                .keyboardShortcut(.defaultAction)
                .disabled(range == nil)
            }
        }
        .padding(24)
        .frame(width: 420)
    }
}
