import Foundation
import Observation

struct HealthContext: Sendable {
    let serverState: String
    let serverPort: UInt16
    let lastProbe: LoopbackProbe?
    let isReady: Bool
    let initializedModules: [String]
    let databaseReachable: Bool
    let criticalErrors: Int
    let datasetCount: Int
    let externalRequests: Int
    let networkStatus: String
    let lastBootError: String?
}

/// Внутрішній контроль працездатності. Кожен статус ґрунтується на реальній
/// перевірці, а не на константі.
@MainActor
@Observable
final class HealthMonitor {
    private(set) var checks: [HealthCheck] = []
    private(set) var overall: HealthStatus = .warning
    private(set) var resource = ResourceSnapshot.empty
    private(set) var lastUpdated = Date()
    private(set) var sampleInterval: TimeInterval = 0

    private var previousSample = SystemMetrics.sample()
    private var timerTask: Task<Void, Never>?
    private var contextProvider: (@MainActor () -> HealthContext)?

    private static let expectedModules = [
        "Database", "Seeds", "Parser", "Server", "Importer", "Notifications"
    ]

    func start(contextProvider: @escaping @MainActor () -> HealthContext) {
        self.contextProvider = contextProvider
        timerTask?.cancel()
        timerTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let provider = self.contextProvider else { return }
                self.refresh(context: provider())
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
        }
    }

    func stop() {
        timerTask?.cancel()
        timerTask = nil
    }

    func refresh(context: HealthContext) {
        let current = SystemMetrics.sample()
        resource = current.withCPU(
            SystemMetrics.cpuFraction(from: previousSample, to: current)
        )
        sampleInterval = current.uptime - previousSample.uptime
        previousSample = current
        lastUpdated = Date()

        var result: [HealthCheck] = []

        let serverStatus: HealthStatus
        if context.serverState == "running", context.serverPort > 0, context.lastProbe?.isHealthy == true {
            serverStatus = .ok
        } else if context.serverState == "running" || context.serverState == "starting" {
            serverStatus = .warning
        } else {
            serverStatus = .critical
        }
        result.append(HealthCheck(
            id: "server",
            title: "Локальний сервер",
            detail: "\(context.serverState), порт \(context.serverPort == 0 ? "—" : String(context.serverPort))"
                + (context.lastProbe?.isHealthy == true
                   ? " · відповідає за \(String(format: "%.0f", (context.lastProbe?.latency ?? 0) * 1000)) мс"
                   : " · перевірка не пройшла"),
            status: serverStatus,
            symbolName: "server.rack"
        ))

        result.append(HealthCheck(
            id: "database",
            title: "Локальна база даних",
            detail: context.databaseReachable
                ? "SwiftData доступна · наборів: \(context.datasetCount)"
                : "Не вдалося відкрити сховище",
            status: context.databaseReachable ? .ok : .critical,
            symbolName: "cylinder.split.1x2"
        ))

        let missing = Set(Self.expectedModules).subtracting(context.initializedModules)
        result.append(HealthCheck(
            id: "modules",
            title: "Внутрішні модулі",
            detail: missing.isEmpty
                ? "\(context.initializedModules.count) модулів готові"
                : "Не ініціалізовано: \(missing.sorted().joined(separator: ", "))",
            status: missing.isEmpty ? .ok : .critical,
            symbolName: "puzzlepiece.extension"
        ))

        let errorStatus: HealthStatus = context.criticalErrors == 0
            ? .ok
            : (context.criticalErrors <= 2 ? .warning : .critical)
        result.append(HealthCheck(
            id: "errors",
            title: "Критичні помилки",
            detail: context.criticalErrors == 0
                ? "За останню добу помилок немає"
                : "За останню добу: \(context.criticalErrors)",
            status: errorStatus,
            symbolName: "exclamationmark.octagon"
        ))

        let memoryStatus: HealthStatus = {
            guard let available = resource.availableBytes else { return .warning }
            if available > 100 * 1_048_576 { return .ok }
            if available > 30 * 1_048_576 { return .warning }
            return .critical
        }()
        result.append(memoryStatusCheck(status: memoryStatus))

        let cpuStatus: HealthStatus
        switch resource.cpuFraction {
        case .none: cpuStatus = .warning
        case .some(let value): cpuStatus = value < 0.25 ? .ok : (value < 0.6 ? .warning : .critical)
        }
        result.append(HealthCheck(
            id: "cpu",
            title: "Навантаження процесора",
            detail: "\(resource.cpuPercent) · проба \(String(format: "%.1f", sampleInterval)) с",
            status: cpuStatus,
            symbolName: "cpu"
        ))

        result.append(HealthCheck(
            id: "initialization",
            title: "Ініціалізація",
            detail: context.isReady
                ? "Усі етапи запуску завершено"
                : (context.lastBootError ?? "Триває запуск"),
            status: context.isReady ? .ok : .warning,
            symbolName: "checklist"
        ))

        result.append(HealthCheck(
            id: "offline",
            title: "Автономний режим",
            detail: context.externalRequests == 0
                ? "Зовнішніх запитів немає · \(context.networkStatus)"
                : "Зафіксовано \(context.externalRequests) зовнішніх запитів",
            status: context.externalRequests == 0 ? .ok : .warning,
            symbolName: "airplane"
        ))

        checks = result
        overall = result.map(\.status).max() ?? .warning
    }

    private func memoryStatusCheck(status: HealthStatus) -> HealthCheck {
        HealthCheck(
            id: "memory",
            title: "Оперативна пам'ять",
            detail: "Використано \(resource.residentMB) · доступно \(resource.availableMB)",
            status: status,
            symbolName: "memorychip"
        )
    }

}

private extension ResourceSnapshot {
    func withCPU(_ fraction: Double?) -> ResourceSnapshot {
        ResourceSnapshot(
            residentBytes: residentBytes,
            availableBytes: availableBytes,
            cpuSeconds: cpuSeconds,
            cpuFraction: fraction,
            uptime: uptime,
            sampledAt: sampledAt
        )
    }
}
