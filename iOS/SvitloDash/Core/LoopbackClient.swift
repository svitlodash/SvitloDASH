import Foundation

struct LoopbackProbe: Sendable, Equatable {
    let statusCode: Int?
    let latency: TimeInterval
    let bytes: Int
    let error: String?

    var isHealthy: Bool { (200...299).contains(statusCode ?? 0) }
}

/// Клієнт URLSession, який звертається виключно до власного сервера
/// на 127.0.0.1. Жодного зовнішнього хоста, API-ключа чи токена.
@MainActor
final class LoopbackClient {
    /// Лічильник спроб виходу в зовнішню мережу. Має лишатися нулем:
    /// diagnostics перевіряє саме цю реальну поведінку, а не константу.
    private(set) var externalAttemptCount = 0

    private let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 2
        configuration.timeoutIntervalForResource = 3
        configuration.waitsForConnectivity = false
        configuration.httpAdditionalHeaders = ["Accept": "application/json"]
        return URLSession(configuration: configuration)
    }()

    func probe(port: UInt16, path: String = "/health") async -> LoopbackProbe {
        let started = Date()
        let target = url(port: port, path: path)
        guard isLoopback(target) else { return rejectedProbe() }
        for attempt in 0..<2 {
            do {
                let (data, response) = try await session.data(from: target)
                let status = (response as? HTTPURLResponse)?.statusCode
                return LoopbackProbe(
                    statusCode: status,
                    latency: Date().timeIntervalSince(started),
                    bytes: data.count,
                    error: nil
                )
            } catch {
                // Після щойно піднятого слухача перший контакт іноді не встигає
                // встановити з'єднання в симуляторі. Повторюємо лише ідемпотентний
                // запит стану — жодних побічних ефектів це не має.
                if attempt == 0 {
                    try? await Task.sleep(nanoseconds: 120_000_000)
                    continue
                }
                return LoopbackProbe(
                    statusCode: nil,
                    latency: Date().timeIntervalSince(started),
                    bytes: 0,
                    error: error.localizedDescription
                )
            }
        }
        return rejectedProbe()
    }

    func send(
        port: UInt16,
        path: String,
        method: String = "GET",
        body: Data? = nil
    ) async throws -> (status: Int, data: Data) {
        let target = url(port: port, path: path)
        guard isLoopback(target) else { throw URLError(.badURL) }
        var request = URLRequest(url: target)
        request.httpMethod = method
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let isIdempotent = method == "GET" || method == "HEAD"
        for attempt in 0..<(isIdempotent ? 2 : 1) {
            do {
                let (data, response) = try await session.data(for: request)
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                return (status, data)
            } catch {
                if isIdempotent && attempt == 0 {
                    try? await Task.sleep(nanoseconds: 120_000_000)
                    continue
                }
                throw error
            }
        }
        throw URLError(.cannotConnectToHost)
    }

    private func url(port: UInt16, path: String) -> URL {
        // swiftlint:disable:next force_unwrapping
        URL(string: "http://127.0.0.1:\(port)\(path.hasPrefix("/") ? path : "/" + path)")!
    }

    private func isLoopback(_ url: URL) -> Bool {
        guard url.scheme == "http", let host = url.host else {
            externalAttemptCount += 1
            return false
        }
        guard host == "127.0.0.1" || host == "localhost" else {
            externalAttemptCount += 1
            return false
        }
        return true
    }

    private func rejectedProbe() -> LoopbackProbe {
        LoopbackProbe(
            statusCode: nil,
            latency: 0,
            bytes: 0,
            error: "Зовнішні запити заборонені"
        )
    }
}
