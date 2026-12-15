import Foundation
import Observation
import SwiftUI
import BackgroundTasks
import UserNotifications

/// Послідовний запуск усіх внутрішніх компонентів.
/// Головний екран з'являється тільки після успішної перевірки сервера.
@MainActor
@Observable
final class BootCoordinator {
    enum Step: String, CaseIterable, Identifiable {
        case database
        case seeds
        case parser
        case services
        case server
        case probe

        var id: String { rawValue }

        var title: String {
            switch self {
            case .database: "Ініціалізація локальної бази"
            case .seeds: "Завантаження вбудованих даних"
            case .parser: "Підготовка парсера графіків"
            case .services: "Запуск внутрішніх служб"
            case .server: "Запуск локального сервера"
            case .probe: "Перевірка готовності сервера"
            }
        }

        var symbolName: String {
            switch self {
            case .database: "cylinder.split.1x2"
            case .seeds: "shippingbox"
            case .parser: "waveform.path.ecg"
            case .services: "gearshape.2"
            case .server: "server.rack"
            case .probe: "checkmark.shield"
            }
        }
    }

    private(set) var isReady = false
    private(set) var completedSteps: Set<Step> = []
    private(set) var bootError: String?
    private(set) var initializedModules: [String] = []
    private(set) var store: LocalStore?

    let logStore = LogStore()
    let repository = ScheduleRepository()
    let serverManager = LocalServerManager()
    let importService = ImportExportService()
    let notificationService = NotificationService()
    let reachability = ReachabilityMonitor()
    let healthMonitor = HealthMonitor()
    let loopback = LoopbackClient()

    private var bootTask: Task<Void, Never>?
    private var backgroundRegistered = false

    func boot() async {
        guard !isReady else { return }
        bootTask?.cancel()
        bootTask = Task { [weak self] in
            guard let self else { return }
            await self.performBoot()
        }
        await bootTask?.value
    }

    func retry() {
        Task { [weak self] in
            guard let self else { return }
            self.bootError = nil
            self.completedSteps.removeAll()
            await self.boot()
        }
    }

    private func performBoot() async {
        do {
            if store == nil {
                store = try LocalStore()
                logStore.configure(with: store!)
                completedSteps.insert(.database)
                logStore.info("Boot", "Сховище SwiftData відкрито")
            }

            guard let store else { throw BootError.databaseUnavailable }

            let seeded = store.seedIfNeeded()
            completedSteps.insert(.seeds)
            logStore.info("Boot", "Активних вбудованих наборів: \(store.activeDatasets().count), додано: \(seeded)")

            repository.configure(store: store, logger: logStore)
            completedSteps.insert(.parser)
            logStore.info("Boot", "Роз кодовано наборів: \(repository.datasets.count), регіонів: \(repository.regions.count)")

            importService.configure(store: store, logger: logStore)
            serverManager.configure(logger: logStore)
            await notificationService.refreshAuthorization()
            reachability.start()
            registerBackgroundTasks()
            scheduleBackgroundRefresh()
            completedSteps.insert(.services)

            let router: @Sendable (LocalHTTPRequest) async -> LocalHTTPResponse = { [weak self] request in
                guard let self else {
                    return .error(status: 503, "Застосунок ініціалізується")
                }
                return await MainActor.run {
                    APIRouter.handle(
                        request,
                        repository: self.repository,
                        importer: self.importService,
                        port: self.serverManager.port,
                        state: self.serverManager.state.rawValue,
                        requests: self.serverManager.requestCount
                    )
                }
            }

            await serverManager.startIfNeeded(router: router)
            guard serverManager.state == .running else {
                throw BootError.serverFailed(serverManager.lastError ?? "невідома помилка")
            }
            completedSteps.insert(.server)

            let probe = await loopback.probe(port: serverManager.port)
            guard probe.isHealthy else {
                throw BootError.serverFailed(probe.error ?? "сервер не відповідає")
            }
            completedSteps.insert(.probe)

            initializedModules = [
                "Database", "Seeds", "Parser", "Server", "Importer", "Notifications"
            ]
            healthMonitor.start { [weak self] in
                guard let self else {
                    return HealthContext(
                        serverState: "failed", serverPort: 0, lastProbe: nil,
                        isReady: false, initializedModules: [], databaseReachable: false,
                        criticalErrors: 0, datasetCount: 0, externalRequests: 0,
                        networkStatus: "невідомо", lastBootError: nil
                    )
                }
                return self.healthContext()
            }
            healthMonitor.refresh(context: healthContext())

            isReady = true
            bootError = nil
            logStore.info(
                "Boot",
                "Готово. Локальний API: 127.0.0.1:\(serverManager.port), запитів: \(serverManager.requestCount)"
            )
        } catch {
            bootError = error.localizedDescription
            isReady = false
            logStore.error("Boot", "Помилка запуску: \(error.localizedDescription)")
        }
    }

    func handleScenePhase(_ phase: ScenePhase) {
        switch phase {
        case .active:
            Task { [weak self] in
                guard let self else { return }
                await self.serverManager.ensureRunning()
                if self.isReady { self.healthMonitor.start(contextProvider: { [weak self] in
                    self?.healthContext() ?? HealthContext(
                        serverState: "failed", serverPort: 0, lastProbe: nil,
                        isReady: false, initializedModules: [], databaseReachable: false,
                        criticalErrors: 0, datasetCount: 0, externalRequests: 0,
                        networkStatus: "невідомо", lastBootError: nil
                    )
                }) }
                await self.notificationService.refreshAuthorization()
            }
        case .background:
            healthMonitor.stop()
        case .inactive:
            break
        @unknown default:
            break
        }
    }

    func handleMemoryWarning() {
        repository.clearMemoryCache()
        logStore.warning("Memory", "Отримано попередження про нестачу пам'яті — кеш очищено")
        healthMonitor.refresh(context: healthContext())
    }

    func shutdown() {
        healthMonitor.stop()
        reachability.stop()
        serverManager.stop()
        logStore.info("Boot", "Коректне завершення роботи")
    }

    /// Дозвіл і скасування локальних сповіщень. Пуш-сервер не використовується.
    @discardableResult
    func setNotifications(enabled: Bool) async -> Bool {
        if enabled {
            let granted = await notificationService.requestAuthorization()
            if !granted {
                logStore.warning("Notifications", "Дозвіл на сповіщення не надано")
                return false
            }
            logStore.info("Notifications", "Локальні сповіщення увімкнено")
        } else {
            notificationService.cancelScheduled()
            logStore.info("Notifications", "Локальні сповіщення вимкнено")
        }
        return true
    }

    /// Планує сповіщення тільки для неархівного знімка й тільки локально.
    func scheduleNotifications(
        regionSlug: String,
        regionName: String,
        queue: String,
        kind: DatasetKind
    ) async {
        guard notificationService.isAuthorized else { return }
        let reference = ScheduleEngine.reference(for: repository.datasetDate(kind))
        guard !reference.isHistorical else {
            logStore.info("Notifications", "Архівний знімок — сповіщення не плануємо")
            return
        }
        let segments = repository.segments(
            regionSlug: regionSlug, queueNumber: queue, kind: kind
        )
        let changes = ScheduleEngine.changes(for: segments, after: reference.date)
        await notificationService.schedule(
            region: regionName, queue: queue, changes: changes
        )
    }

    func healthContext() -> HealthContext {
        let since = Calendar.current.date(byAdding: .day, value: -1, to: Date()) ?? Date()
        return HealthContext(
            serverState: serverManager.state.rawValue,
            serverPort: serverManager.port,
            lastProbe: serverManager.lastProbe,
            isReady: isReady,
            initializedModules: initializedModules,
            databaseReachable: store?.isDatabaseReachable() ?? false,
            criticalErrors: store?.criticalErrorCount(since: since) ?? 0,
            datasetCount: repository.datasets.count,
            externalRequests: loopback.externalAttemptCount,
            networkStatus: reachability.statusText,
            lastBootError: bootError
        )
    }

    // MARK: - Supported background work

    private func registerBackgroundTasks() {
        guard !backgroundRegistered else { return }
        backgroundRegistered = true
        BGTaskScheduler.shared.register(
            forTaskWithIdentifier: "com.svitlodash.refresh",
            using: nil
        ) { [weak self] task in
            self?.handleBackgroundRefresh(task)
        }
    }

    private func scheduleBackgroundRefresh() {
        let request = BGProcessingTaskRequest(identifier: "com.svitlodash.refresh")
        request.requiresNetworkConnectivity = false
        request.requiresExternalPower = false
        request.earliestBeginDate = Date().addingTimeInterval(3_600)
        try? BGTaskScheduler.shared.submit(request)
    }

    private func handleBackgroundRefresh(_ task: BGTask) {
        task.expirationHandler = { task.setTaskCompleted(success: false) }
        Task { [weak self] in
            guard let self else {
                task.setTaskCompleted(success: false)
                return
            }
            // Тільки локальна робота: перевірка наборів і локальні сповіщення.
            self.repository.reload()
            self.logStore.info("Background", "Локальна перевірка даних виконана")
            self.scheduleBackgroundRefresh()
            task.setTaskCompleted(success: true)
        }
    }
}

enum BootError: LocalizedError {
    case databaseUnavailable
    case serverFailed(String)

    var errorDescription: String? {
        switch self {
        case .databaseUnavailable: "Не вдалося відкрити локальну базу даних."
        case .serverFailed(let detail): "Локальний сервер не готовий: \(detail)"
        }
    }
}
