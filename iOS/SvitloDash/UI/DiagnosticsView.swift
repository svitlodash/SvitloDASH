import SwiftUI

struct DiagnosticsView: View {
    @Environment(BootCoordinator.self) private var boot
    @State private var probe: LoopbackProbe?
    @State private var isProbing = false
    @State private var isRestarting = false
    @State private var showingClearConfirmation = false

    private var monitor: HealthMonitor { boot.healthMonitor }
    private let columns = [GridItem(.adaptive(minimum: 150), spacing: 12)]

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Image(systemName: monitor.overall.symbolName)
                            .font(.title)
                            .foregroundStyle(statusColor(monitor.overall))
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Стан системи").font(.headline)
                            Text("Оновлено \(monitor.lastUpdated.formatted(date: .omitted, time: .standard))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 4)
                        StatusBadge(status: monitor.overall)
                    }
                    Text(summaryText)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .frame(minHeight: 92)
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Стан системи: \(monitor.overall.label)")
            }

            Section("Перевірки") {
                ForEach(monitor.checks) { check in
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: check.symbolName)
                            .foregroundStyle(statusColor(check.status))
                            .frame(width: 24)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(check.title).font(.body)
                            Text(check.detail)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 4)
                        StatusBadge(status: check.status, compact: true)
                    }
                    .frame(minHeight: 54)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(check.title)
                    .accessibilityValue("\(check.status.label). \(check.detail)")
                }
            }

            Section("Ресурси") {
                LazyVGrid(columns: columns, spacing: 12) {
                    MetricTile(
                        title: "Пам'ять процесу",
                        value: monitor.resource.residentMB,
                        symbolName: "memorychip"
                    )
                    MetricTile(
                        title: "Доступно пам'яті",
                        value: monitor.resource.availableMB,
                        symbolName: "battery.100.bolt"
                    )
                    MetricTile(
                        title: "Процесор",
                        value: monitor.resource.cpuPercent,
                        symbolName: "cpu"
                    )
                    MetricTile(
                        title: "Запитів обслуговано",
                        value: "\(boot.serverManager.requestCount)",
                        symbolName: "arrow.left.arrow.right"
                    )
                }
                .padding(.vertical, 4)
            }

            Section("Локальний API") {
                LabeledContent("Адреса", value: "127.0.0.1:\(boot.serverManager.port)")
                LabeledContent("Стан", value: boot.serverManager.state.rawValue)
                LabeledContent(
                    "Перезапусків",
                    value: "\(boot.serverManager.restartCount)"
                )
                if let startedAt = boot.serverManager.startedAt {
                    LabeledContent(
                        "Час роботи",
                        value: Duration.seconds(boot.serverManager.lastProbe == nil
                            ? 0
                            : Date().timeIntervalSince(startedAt)).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .abbreviated))
                    )
                }
                if let probe {
                    HStack(spacing: 10) {
                        Image(systemName: probe.isHealthy ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(probe.isHealthy ? Color.green : Color.red)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(probe.isHealthy
                                 ? "Відповідь \(probe.statusCode.map(String.init) ?? "—")"
                                 : (probe.error ?? "Немає відповіді"))
                                .font(.subheadline)
                            Text("\(String(format: "%.0f", probe.latency * 1000)) мс · \(probe.bytes) байт")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                }
                Button {
                    Task { await sendProbe() }
                } label: {
                    Label(
                        isProbing ? "Надсилаємо запит…" : "Надіслати GET /health",
                        systemImage: "network"
                    )
                    .frame(minHeight: 44)
                }
                .disabled(isProbing)
            }

            Section("Керування") {
                Button {
                    Task { await restartServer() }
                } label: {
                    Label(
                        isRestarting ? "Перезапускаємо…" : "Перезапустити локальний сервер",
                        systemImage: "arrow.triangle.2.circlepath"
                    )
                    .frame(minHeight: 44)
                }
                .disabled(isRestarting)

                NavigationLink {
                    SettingsView()
                } label: {
                    Label("Налаштування", systemImage: "gearshape")
                        .frame(minHeight: 44)
                }

                Button(role: .destructive) {
                    showingClearConfirmation = true
                } label: {
                    Label("Очистити журнал помилок", systemImage: "trash")
                        .frame(minHeight: 44)
                }
            }

            if boot.logStore.entries.isEmpty {
                Section("Журнал") {
                    Text("Помилок і попереджень немає — це нормальний стан.")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            } else {
                Section("Журнал") {
                    ForEach(boot.logStore.entries) { entry in
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: entry.level == .error
                                 ? "exclamationmark.octagon.fill"
                                 : "exclamationmark.triangle.fill")
                                .foregroundStyle(entry.level == .error ? Color.red : Color.orange)
                                .accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(entry.message).font(.caption)
                                Text("\(entry.component) · \(entry.timestamp.formatted(date: .omitted, time: .standard))")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .frame(minHeight: 44)
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Діагностика")
        .task {
            monitor.refresh(context: boot.healthContext())
        }
        .refreshable {
            monitor.refresh(context: boot.healthContext())
            await sendProbe()
        }
        .confirmationDialog(
            "Очистити журнал?",
            isPresented: $showingClearConfirmation,
            titleVisibility: .visible
        ) {
            Button("Очистити", role: .destructive) {
                boot.logStore.clear()
            }
            Button("Скасувати", role: .cancel) {}
        } message: {
            Text("Поточні записи журналу буде видалено з локальної бази.")
        }
    }

    private var summaryText: String {
        switch monitor.overall {
        case .ok: "Усі перевірені компоненти працюють локально."
        case .warning: "Є попередження — перевірте список нижче."
        case .critical: "Виявлено критичну проблему. Спробуйте перезапустити сервер."
        }
    }

    private func statusColor(_ status: HealthStatus) -> Color {
        switch status {
        case .ok: .green
        case .warning: .orange
        case .critical: .red
        }
    }

    private func sendProbe() async {
        isProbing = true
        let result = await boot.loopback.probe(port: boot.serverManager.port)
        probe = result
        boot.serverManager.recordProbe(result)
        monitor.refresh(context: boot.healthContext())
        isProbing = false
    }

    private func restartServer() async {
        isRestarting = true
        await boot.serverManager.restart()
        let result = await boot.loopback.probe(port: boot.serverManager.port)
        probe = result
        boot.serverManager.recordProbe(result)
        monitor.refresh(context: boot.healthContext())
        isRestarting = false
    }
}
