import Foundation
import Observation

/// Керує життєвим циклом локального сервера: запуск, перевірка, відновлення,
/// коректна зупинка. Не намагається тримати сервер живим після завершення
/// процесу iOS — це неможливо і не імітується.
@MainActor
@Observable
final class LocalServerManager {
    enum State: String, Sendable {
        case idle
        case starting
        case running
        case recovering
        case stopped
        case failed
    }

    private(set) var state: State = .idle
    private(set) var port: UInt16 = 0
    private(set) var lastError: String?
    private(set) var lastProbe: LoopbackProbe?
    private(set) var requestCount = 0
    private(set) var restartCount = 0
    private(set) var startedAt: Date?

    private let server = LocalHTTPServer()
    private let client = LoopbackClient()
    private weak var logger: LogStore?

    private var router: (@Sendable (LocalHTTPRequest) async -> LocalHTTPResponse)?
    private var startTask: Task<Void, Never>?
    private var recoveryTask: Task<Void, Never>?

    func configure(logger: LogStore) {
        self.logger = logger
    }

    /// Головна точка запуску. Повторні виклики не створюють другий listener.
    func startIfNeeded(
        router: @escaping @Sendable (LocalHTTPRequest) async -> LocalHTTPResponse
    ) async {
        guard state != .running, state != .starting else { return }
        startTask?.cancel()
        startTask = Task { [weak self] in
            guard let self else { return }
            await self.performStart(router: router)
        }
        await startTask?.value
    }

    /// Повернення у застосунок після background/lock — завжди перевіряємо
    /// реальний стан, а не припускаємо, що сервер лишився живим.
    func ensureRunning() async {
        switch state {
        case .running:
            let probe = await client.probe(port: port)
            lastProbe = probe
            if !probe.isHealthy {
                logger?.warning("Server", "Сервер не відповідає, перезапускаємо")
                await restart()
            }
        case .idle, .stopped, .failed:
            if let router {
                await startIfNeeded(router: router)
            }
        case .starting, .recovering:
            break
        }
    }

    func restart() async {
        await startTask?.value
        stop()
        restartCount += 1
        state = .recovering
        guard let router else { return }
        await startIfNeeded(router: router)
    }

    /// Діагностика надсилає власний запит і повідомляє результат монітору.
    func recordProbe(_ probe: LoopbackProbe) {
        lastProbe = probe
    }

    func stop() {
        recoveryTask?.cancel()
        recoveryTask = nil
        startTask?.cancel()
        startTask = nil
        server.stop()
        state = .stopped
        port = 0
    }

    // MARK: - Internals

    private func performStart(
        router: @escaping @Sendable (LocalHTTPRequest) async -> LocalHTTPResponse
    ) async {
        self.router = router
        state = .starting
        lastError = nil
        do {
            let boundPort = try await server.start(
                handler: router,
                onRequest: { [weak self] in
                    Task { @MainActor [weak self] in
                        self?.requestCount += 1
                    }
                },
                onEvent: { [weak self] event in
                    Task { @MainActor [weak self] in
                        self?.apply(event)
                    }
                }
            )
            port = boundPort
            state = .running
            startedAt = Date()
            logger?.info("Server", "Локальний сервер запущено на 127.0.0.1:\(boundPort)")

            let probe = await client.probe(port: boundPort)
            lastProbe = probe
            guard probe.isHealthy else {
                throw LocalServerError.readyTimeout
            }
        } catch {
            lastError = error.localizedDescription
            logger?.error("Server", error.localizedDescription)
            if state == .running { server.stop() }
            state = .failed
            scheduleRecovery()
        }
    }

    private func apply(_ event: LocalServerEvent) {
        switch event {
        case .ready(let readyPort):
            port = readyPort
        case .failed(let detail):
            lastError = detail
            logger?.error("Server", "Збій listener-а: \(detail)")
            if state == .running || state == .starting {
                state = .failed
                scheduleRecovery()
            }
        case .cancelled, .stopped:
            if state == .running {
                state = .stopped
                logger?.warning("Server", "Listener зупинено системою")
                scheduleRecovery()
            }
        }
    }

    private func scheduleRecovery() {
        guard recoveryTask == nil else { return }
        let attempt = restartCount + 1
        guard attempt <= 5 else {
            state = .failed
            logger?.error("Server", "Досягнуто межі автоматичних спроб відновлення")
            return
        }
        let delay = UInt64(min(attempt, 4)) * 500_000_000
        recoveryTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: delay)
            guard let self, !Task.isCancelled else { return }
            self.recoveryTask = nil
            self.restartCount = attempt
            await self.restart()
        }
    }
}
