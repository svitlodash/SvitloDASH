import SwiftUI

struct HomeView: View {
    @Binding var tabSelection: Int
    @Environment(BootCoordinator.self) private var boot
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @AppStorage("selectedRegion") private var regionSlug = "kyiv"
    @AppStorage("selectedQueue") private var queueNumber = "1.1"
    @AppStorage("selectedKind") private var kindRaw = DatasetKind.core.rawValue
    @AppStorage("notificationsEnabled") private var notificationsEnabled = false

    @State private var showingSettings = false

    private var kind: DatasetKind { DatasetKind(rawValue: kindRaw) ?? .core }

    private var availableRegions: [RegionSummary] {
        boot.repository.regions.filter { $0.kinds.contains(kind) }
    }

    private var regionName: String { boot.repository.regionName(slug: regionSlug) }
    private var queueOptions: [String] {
        boot.repository.queueOptions(regionSlug: regionSlug, kind: kind)
    }
    private var segments: [ScheduleEngine.Segment] {
        boot.repository.segments(regionSlug: regionSlug, queueNumber: queueNumber, kind: kind)
    }
    private var datasetDate: String? { boot.repository.datasetDate(kind) }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { timeline in
            content(at: timeline.date)
        }
        .navigationTitle("Головна")
        .navigationBarTitleDisplayMode(.large)
        .toolbar {
            Button {
                showingSettings = true
            } label: {
                Image(systemName: "gearshape")
            }
            .accessibilityLabel("Налаштування")
            .accessibilityHint("Відкрити налаштування додатка")
        }
        .navigationDestination(isPresented: $showingSettings) {
            SettingsView()
        }
        .onAppear { normalizeSelection() }
        .onChange(of: regionSlug) { _, _ in normalizeSelection() }
        .onChange(of: kindRaw) { _, _ in normalizeSelection() }
        .onChange(of: notificationsEnabled) { _, enabled in
            Task {
                if await boot.setNotifications(enabled: enabled) {
                    if enabled { await scheduleCurrentChanges() }
                } else {
                    notificationsEnabled = false
                }
            }
        }
        .task(id: "\(regionSlug)-\(queueNumber)-\(kindRaw)-\(notificationsEnabled)") {
            if notificationsEnabled { await scheduleCurrentChanges() }
        }
    }

    private func content(at now: Date) -> some View {
        let reference = ScheduleEngine.reference(for: datasetDate, now: now)
        let status = ScheduleEngine.status(
            for: segments, at: reference.date, now: now, isHistorical: reference.isHistorical
        )
        let changes = ScheduleEngine.changes(for: segments, after: reference.date, limit: 4)
        let emergency = boot.repository.emergencyReport()

        return ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header
                statusCard(status: status, now: now)
                selectors
                if reference.isHistorical {
                    historicalNotice
                }
                if emergency.activeCount > 0 {
                    emergencyCard(report: emergency)
                }
                changesSection(changes: changes, historical: reference.isHistorical)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 16)
        }
        .background(Color(.systemGroupedBackground))
        .refreshable {
            await boot.serverManager.ensureRunning()
            boot.repository.reload()
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("СвітлоДаш")
                .font(.largeTitle.bold())
            HStack(spacing: 10) {
                Label("Локально · без інтернету", systemImage: "lock.shield")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Spacer(minLength: 4)
                StatusBadge(status: serverStatus, compact: true)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var serverStatus: HealthStatus {
        switch boot.serverManager.state {
        case .running: boot.serverManager.lastProbe?.isHealthy == true ? .ok : .warning
        case .starting, .recovering: .warning
        case .idle, .stopped, .failed: .critical
        }
    }

    private func statusCard(status: QueueStatus, now: Date) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 14) {
                Image(systemName: status.symbolName)
                    .font(.system(size: 38))
                    .foregroundStyle(status.hasPower ? Color.green : Color.orange)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    Text(status.title)
                        .font(.title2.bold())
                    Text("\(regionName) · черга \(queueNumber)")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
            }

            if let changeAt = status.changeAt, let seconds = status.secondsToChange, seconds > 0 {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Зміна через \(ScheduleEngine.durationString(seconds: seconds))")
                        .font(.headline)
                    if let start = status.slotStart, let end = status.slotEnd {
                        ProgressView(
                            value: min(1, max(0, now.timeIntervalSince(start) / max(1, end.timeIntervalSince(start))))
                        )
                        .tint(status.hasPower ? .green : .orange)
                    }
                    Text("Очікуваний час: \(ScheduleEngine.timeString(changeAt)) за київським часом")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else {
                Text("Протягом доби змін не передбачено")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }

            if segments.isEmpty {
                Text("Для цієї черги немає локального графіка. Оберіть інше джерело або імпортуйте дані.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else {
                TimelineBar(segments: segments, showsMarker: !status.isHistorical)
                LegendRow()
            }
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.regularMaterial, in: .rect(cornerRadius: 24))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(status.title), черга \(queueNumber)")
        .accessibilityHint(status.changeAt.map { "Наступна зміна о \(ScheduleEngine.timeString($0))" } ?? "")
        .animation(reduceMotion ? nil : .snappy, value: status.hasPower)
    }

    private var selectors: some View {
        VStack(spacing: 12) {
            Menu {
                ForEach(availableRegions) { region in
                    Button {
                        if regionSlug != region.slug {
                            regionSlug = region.slug
                            queueNumber = ""
                        }
                    } label: {
                        Label(region.name, systemImage: region.slug == regionSlug ? "checkmark" : "mappin")
                    }
                }
            } label: {
                selectorRow(title: "Регіон", value: regionName, symbol: "mappin.and.ellipse")
            }
            .accessibilityLabel("Регіон: \(regionName)")

            Menu {
                ForEach(queueOptions, id: \.self) { number in
                    Button {
                        queueNumber = number
                    } label: {
                        Label("Черга \(number)", systemImage: number == queueNumber ? "checkmark" : "number")
                    }
                }
            } label: {
                selectorRow(
                    title: "Черга",
                    value: queueNumber.isEmpty ? "Оберіть чергу" : queueNumber,
                    symbol: "number"
                )
            }
            .accessibilityLabel("Черга: \(queueNumber.isEmpty ? "не обрано" : queueNumber)")
        }
    }

    private func selectorRow(title: String, value: String, symbol: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol)
                .foregroundStyle(.tint)
                .frame(width: 26)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.caption).foregroundStyle(.secondary)
                Text(value).font(.body.weight(.semibold)).lineLimit(1)
            }
            Spacer(minLength: 4)
            Image(systemName: "chevron.up.chevron.down")
                .font(.caption)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
        }
        .frame(minHeight: 56)
        .padding(.horizontal, 14)
        .background(.regularMaterial, in: .rect(cornerRadius: 16))
        .contentShape(Rectangle())
    }

    private var historicalNotice: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Архівний знімок", systemImage: "clock.arrow.circlepath")
                .font(.headline)
            Text("Локальні дані від \(datasetDate ?? "невідомої дати"). Показано перегляд графіка на поточний час доби — це не live-дані.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            Button("Керувати даними") { tabSelection = 2 }
                .font(.subheadline.weight(.semibold))
                .frame(minHeight: 44)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(.regularMaterial, in: .rect(cornerRadius: 16))
    }

    private func emergencyCard(report: EmergencyReport) -> some View {
        NavigationLink {
            EmergencyListView(report: report)
        } label: {
            HStack(spacing: 12) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .symbolRenderingMode(.multicolor)
                    .imageScale(.large)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Аварійні відключення")
                        .font(.headline)
                    Text("\(report.activeCount) областей у локальному знімку")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.forward")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
            .frame(minHeight: 58)
            .padding(14)
            .background(.regularMaterial, in: .rect(cornerRadius: 16))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Аварійні відключення, \(report.activeCount) областей")
        .accessibilityHint("Відкрити список")
    }

    private func changesSection(changes: [QueueChange], historical: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Найближчі зміни").font(.headline)
            if changes.isEmpty {
                Text(historical
                     ? "Змін у знімку не передбачено."
                     : "Наступних змін сьогодні немає.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                ForEach(changes) { change in
                    HStack(spacing: 12) {
                        Image(systemName: change.symbolName)
                            .foregroundStyle(change.hasPower ? Color.green : Color.orange)
                            .frame(width: 26)
                            .accessibilityHidden(true)
                        Text(change.label).font(.body)
                        Spacer(minLength: 4)
                        Text(ScheduleEngine.timeString(change.at))
                            .font(.subheadline.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(
                        "\(change.label) о \(ScheduleEngine.timeString(change.at))"
                    )
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(.regularMaterial, in: .rect(cornerRadius: 18))
    }

    // MARK: - Actions

    private func normalizeSelection() {
        let regions = availableRegions
        if !regions.contains(where: { $0.slug == regionSlug }) {
            regionSlug = regions.first?.slug ?? "kyiv"
            queueNumber = ""
        }
        let options = queueOptions
        if !options.contains(queueNumber) {
            queueNumber = options.first ?? ""
        }
    }

    private func scheduleCurrentChanges() async {
        await boot.scheduleNotifications(
            regionSlug: regionSlug,
            regionName: regionName,
            queue: queueNumber,
            kind: kind
        )
    }
}

struct EmergencyListView: View {
    let report: EmergencyReport

    var body: some View {
        List {
            Section {
                ForEach(report.areas) { area in
                    HStack(spacing: 12) {
                        Image(systemName: "bolt.slash.fill")
                            .foregroundStyle(.orange)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(area.name).font(.body)
                            Text("Рівень \(area.level)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                }
            } header: {
                Text("Знімок від \(report.generatedAt ?? "невідомої дати")")
            }
        }
        .navigationTitle("Аварійні відключення")
        .navigationBarTitleDisplayMode(.inline)
    }
}
