import SwiftUI

struct ScheduleView: View {
    @Environment(BootCoordinator.self) private var boot
    @State private var searchText = ""
    @State private var kindFilter: DatasetKind?

    private var regions: [RegionSummary] {
        let base = boot.repository.regions.filter { region in
            kindFilter.map { region.kinds.contains($0) } ?? true
        }
        guard !searchText.isEmpty else { return base }
        return base.filter {
            $0.name.localizedCaseInsensitiveContains(searchText)
                || $0.slug.localizedCaseInsensitiveContains(searchText)
        }
    }

    var body: some View {
        List {
            if regions.isEmpty {
                Section {
                    InformativeEmptyState(
                        symbolName: "magnifyingglass",
                        title: "Нічого не знайдено",
                        message: "Змініть запит або джерело даних. Усі дані зберігаються на пристрої."
                    )
                }
            } else {
                Section {
                    ForEach(regions) { region in
                        NavigationLink {
                            RegionScheduleView(
                                regionSlug: region.slug,
                                initialKind: region.kinds.first ?? .core
                            )
                        } label: {
                            RegionRow(region: region)
                        }
                    }
                } header: {
                    Text("\(regions.count) регіонів у локальних даних")
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Графік")
        .searchable(text: $searchText, prompt: "Пошук регіону")
        .toolbar {
            Menu {
                Button("Усі джерела") { kindFilter = nil }
                Divider()
                ForEach(DatasetKind.allCases.filter { boot.repository.dataset($0) != nil }) { kind in
                    Button {
                        kindFilter = kind
                    } label: {
                        Label(kind.label, systemImage: kind.symbolName)
                    }
                }
            } label: {
                Label("Джерело", systemImage: "line.3.horizontal.decrease.circle")
            }
            .accessibilityLabel("Фільтр за джерелом даних")
        }
    }
}

private struct RegionRow: View {
    let region: RegionSummary

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(region.name)
                .font(.body)
            HStack(spacing: 6) {
                ForEach(region.kinds, id: \.self) { kind in
                    Text(kind.shortLabel)
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(.quaternary, in: .capsule)
                }
            }
        }
        .frame(minHeight: 52)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(region.name)
        .accessibilityValue("Джерела: \(region.kinds.map(\.label).joined(separator: ", "))")
    }
}

struct RegionScheduleView: View {
    let regionSlug: String
    @State private var kind: DatasetKind
    @AppStorage("selectedQueue") private var queueNumber = "1.1"

    @Environment(BootCoordinator.self) private var boot
    @State private var queueSearch = ""
    @State private var compactDay = 0

    init(regionSlug: String, initialKind: DatasetKind) {
        self.regionSlug = regionSlug
        _kind = State(initialValue: initialKind)
    }

    private var regionName: String { boot.repository.regionName(slug: regionSlug) }
    private var region: ScheduleRegion? {
        boot.repository.snapshot(kind)?.value.regions.first { $0.slug == regionSlug }
    }
    private var options: [String] {
        let all = boot.repository.queueOptions(regionSlug: regionSlug, kind: kind)
        guard !queueSearch.isEmpty else { return all }
        return all.filter { $0.localizedCaseInsensitiveContains(queueSearch) }
    }
    private var segments: [ScheduleEngine.Segment] {
        boot.repository.segments(
            regionSlug: regionSlug,
            queueNumber: queueNumber,
            kind: kind,
            day: compactDay
        )
    }
    private var slots: [ResolvedSlot] {
        let reference = ScheduleEngine.reference(for: boot.repository.datasetDate(kind))
        return ScheduleEngine.resolvedSlots(for: segments, on: reference.date)
    }
    private var availableKinds: [DatasetKind] {
        boot.repository.regions.first { $0.slug == regionSlug }?.kinds ?? [kind]
    }

    var body: some View {
        Group {
            if segments.isEmpty {
                InformativeEmptyState(
                    symbolName: "calendar.badge.exclamationmark",
                    title: "Графік недоступний",
                    message: region?.note
                        ?? boot.repository.dataset(kind)?.note
                        ?? "Для цього регіону й джерела немає опублікованого графіка. Імпортуйте свіжий локальний набір на вкладці «Дані»."
                )
            } else {
                List {
                    if kind == .kyivCompact {
                        Section("День тижня") {
                            Picker("День", selection: $compactDay) {
                                ForEach(0..<7, id: \.self) { day in
                                    Text(weekdayName(day)).tag(day)
                                }
                            }
                            .pickerStyle(.segmented)
                            .accessibilityLabel("День тижня")
                        }
                    }

                    Section("Черга") {
                        Menu {
                            ForEach(options, id: \.self) { number in
                                Button {
                                    queueNumber = number
                                } label: {
                                    Label("Черга \(number)", systemImage: number == queueNumber ? "checkmark" : "number")
                                }
                            }
                        } label: {
                            HStack {
                                Text("Черга \(queueNumber.isEmpty ? "—" : queueNumber)")
                                Spacer()
                                Image(systemName: "chevron.up.chevron.down")
                                    .foregroundStyle(.secondary)
                            }
                            .frame(minHeight: 44)
                            .contentShape(Rectangle())
                        }
                        .accessibilityLabel("Черга \(queueNumber)")
                        .accessibilityHint("Оберіть чергу зі списку")
                    }

                    Section("Доба") {
                        TimelineBar(segments: segments, showsMarker: true)
                        LegendRow()
                        HStack {
                            Text("00:00"); Spacer(); Text("06:00"); Spacer()
                            Text("12:00"); Spacer(); Text("18:00"); Spacer(); Text("24:00")
                        }
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.tertiary)
                        .accessibilityHidden(true)
                    }

                    Section("Інтервали") {
                        ForEach(slots) { slot in
                            HStack(spacing: 12) {
                                Image(systemName: slot.hasPower ? "bolt.fill" : "bolt.slash.fill")
                                    .foregroundStyle(slot.hasPower ? Color.green : Color.orange)
                                    .frame(width: 26)
                                    .accessibilityHidden(true)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(ScheduleEngine.timeString(slot.start)) – \(ScheduleEngine.timeString(slot.end))")
                                        .font(.body.monospacedDigit())
                                    Text(slot.hasPower ? "Світло є" : "Відключення")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Spacer(minLength: 4)
                                Text("\(slot.durationMinutes) хв")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            .frame(minHeight: 48)
                            .accessibilityElement(children: .combine)
                            .accessibilityLabel(
                                "\(ScheduleEngine.timeString(slot.start)) до \(ScheduleEngine.timeString(slot.end)), "
                                + (slot.hasPower ? "світло є" : "відключення")
                                + ", \(slot.durationMinutes) хвилин"
                            )
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .searchable(text: $queueSearch, prompt: "Пошук черги")
            }
        }
        .navigationTitle(regionName)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if availableKinds.count > 1 {
                Picker("Джерело", selection: $kind) {
                    ForEach(availableKinds, id: \.self) { source in
                        Text(source.shortLabel).tag(source)
                    }
                }
                .pickerStyle(.menu)
                .accessibilityLabel("Джерело даних")
            }
        }
        .onAppear {
            if !boot.repository.queueOptions(regionSlug: regionSlug, kind: kind).contains(queueNumber) {
                queueNumber = boot.repository.queueOptions(regionSlug: regionSlug, kind: kind).first ?? ""
            }
        }
        .onChange(of: kind) { _, _ in
            queueNumber = boot.repository.queueOptions(regionSlug: regionSlug, kind: kind).first ?? ""
        }
    }

    private func weekdayName(_ index: Int) -> String {
        Calendar.current.shortWeekdaySymbols[index % 7]
    }
}
