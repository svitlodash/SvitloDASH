import SwiftUI
import UIKit

struct SettingsView: View {
    @Environment(BootCoordinator.self) private var boot

    @AppStorage("notificationsEnabled") private var notificationsEnabled = false
    @AppStorage("selectedRegion") private var regionSlug = "kyiv"
    @AppStorage("selectedQueue") private var queueNumber = "1.1"
    @AppStorage("selectedKind") private var kindRaw = DatasetKind.core.rawValue

    @State private var authorizationText = "Перевіряється…"
    @State private var showingResetConfirmation = false

    private var version: String {
        let short = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        return "\(short ?? "1.0") (\(build ?? "1"))"
    }

    var body: some View {
        List {
            Section("Сповіщення") {
                Toggle("Сповіщати про зміни черги", isOn: $notificationsEnabled)
                    .frame(minHeight: 44)
                    .accessibilityHint("Використовуються лише локальні сповіщення iOS")

                Label(authorizationText, systemImage: "bell.badge")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Text("Сповіщення плануються з локального графіка. Для архівних знімків вони не створюються, щоб не показувати хибні сигнали.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }

            Section("Вибрані дані") {
                LabeledContent("Джерело", value: kind.label)
                LabeledContent("Регіон", value: boot.repository.regionName(slug: regionSlug))
                LabeledContent("Черга", value: queueNumber.isEmpty ? "—" : queueNumber)

                Button("Скинути вибір на типові значення") {
                    showingResetConfirmation = true
                }
                .frame(minHeight: 44)
            }

            Section("Обмеження iOS") {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Локальний сервер працює, поки процес застосунку активний. Після блокування, переведення у фон або завершення системи iOS може його зупинити — це неможливо обійти без зовнішнього сервера.")
                    Text("Коли ви повертаєтесь у застосунок, стан сервера перевіряється і він запускається повторно. Свіжі дані можна додати імпортом локального JSON-архіву.")
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
            }

            Section("Приватність") {
                VStack(alignment: .leading, spacing: 8) {
                    Label("Усі дані зберігаються тільки на цьому пристрої.", systemImage: "lock.shield")
                    Label("Зовнішні API, ключі та облікові записи не використовуються.", systemImage: "hand.raised")
                    Label("Локальний HTTP-сервер слухає тільки 127.0.0.1.", systemImage: "network")
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
            }

            Section("Про застосунок") {
                LabeledContent("Версія", value: version)
                LabeledContent("Мінімальна версія iOS", value: "17.0")
                LabeledContent("Активних наборів", value: "\(boot.repository.datasets.count)")
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("Налаштування")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await boot.notificationService.refreshAuthorization()
            authorizationText = boot.notificationService.isAuthorized
                ? "Дозвіл надано"
                : "Дозвіл не надано — увімкніть у системних налаштуваннях"
        }
        .onChange(of: notificationsEnabled) { _, enabled in
            Task {
                if await boot.setNotifications(enabled: enabled), enabled {
                    await boot.scheduleNotifications(
                        regionSlug: regionSlug,
                        regionName: boot.repository.regionName(slug: regionSlug),
                        queue: queueNumber,
                        kind: kind
                    )
                    await boot.notificationService.refreshAuthorization()
                    authorizationText = boot.notificationService.isAuthorized
                        ? "Дозвіл надано"
                        : "Дозвіл не надано"
                } else if !enabled {
                    await boot.notificationService.refreshAuthorization()
                    authorizationText = boot.notificationService.isAuthorized
                        ? "Дозвіл надано, сповіщення вимкнено"
                        : "Дозвіл не надано"
                } else {
                    notificationsEnabled = false
                }
            }
        }
        .confirmationDialog(
            "Скинути вибір?",
            isPresented: $showingResetConfirmation,
            titleVisibility: .visible
        ) {
            Button("Скинути", role: .destructive) {
                regionSlug = "kyiv"
                queueNumber = "1.1"
                kindRaw = DatasetKind.core.rawValue
            }
            Button("Скасувати", role: .cancel) {}
        } message: {
            Text("На головному екрані буде обрано типові джерело, регіон і чергу. Самі дані не видаляються.")
        }
    }

    private var kind: DatasetKind {
        DatasetKind(rawValue: kindRaw) ?? .core
    }
}
