import Foundation
import Network

struct LocalHTTPRequest: Sendable {
    let method: String
    let path: String
    let query: [String: String]
    let headers: [String: String]
    let body: Data
}

struct LocalHTTPResponse: Sendable {
    let status: Int
    let contentType: String
    let body: Data

    static func json(_ object: [String: Any], status: Int = 200) -> LocalHTTPResponse {
        let data = (try? JSONSerialization.data(
            withJSONObject: object,
            options: [.sortedKeys, .withoutEscapingSlashes]
        )) ?? Data("{\"error\":\"serialization\"}".utf8)
        return LocalHTTPResponse(
            status: status,
            contentType: "application/json; charset=utf-8",
            body: data
        )
    }

    static func rawJSON(_ data: Data, status: Int = 200) -> LocalHTTPResponse {
        LocalHTTPResponse(status: status, contentType: "application/json; charset=utf-8", body: data)
    }

    static func error(status: Int, _ message: String) -> LocalHTTPResponse {
        .json(["error": message], status: status)
    }
}

enum LocalServerEvent: Sendable {
    case ready(port: UInt16)
    case failed(String)
    case cancelled
    case stopped
}

enum LocalServerError: LocalizedError {
    case alreadyRunning
    case startFailed(String)
    case readyTimeout

    var errorDescription: String? {
        switch self {
        case .alreadyRunning: "Локальний сервер уже запущено."
        case .startFailed(let detail): "Не вдалося запустити локальний сервер: \(detail)"
        case .readyTimeout: "Локальний сервер не відповів вчасно під час запуску."
        }
    }
}

/// Мінімальний HTTP/1.1 сервер на loopback-інтерфейсі всередині процесу додатка.
/// Не відкриває зовнішній порт і не має сторонніх залежностей: для локального
/// API всередині пісочниці iOS Vapor не потрібен.
final class LocalHTTPServer: @unchecked Sendable {
    private static let maxRequestBytes = 1_048_576
    private static let maxHeaderBytes = 16_384

    private let lock = NSLock()
    private let queue = DispatchQueue(label: "com.svitlodash.local.http", qos: .utility)
    private var listener: NWListener?
    private var connections: [ObjectIdentifier: NWConnection] = [:]
    private var handler: (@Sendable (LocalHTTPRequest) async -> LocalHTTPResponse)?
    private var onRequest: (@Sendable () -> Void)?
    private var onEvent: (@Sendable (LocalServerEvent) -> Void)?
    private var readyContinuation: CheckedContinuation<UInt16, Error>?
    private var readyTimeoutTask: Task<Void, Never>?
    private var boundPort: UInt16 = 0

    func start(
        handler: @escaping @Sendable (LocalHTTPRequest) async -> LocalHTTPResponse,
        onRequest: @escaping @Sendable () -> Void,
        onEvent: @escaping @Sendable (LocalServerEvent) -> Void
    ) async throws -> UInt16 {
        let alreadyRunning = lock.withLock { listener != nil }
        guard !alreadyRunning else { throw LocalServerError.alreadyRunning }

        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = NWEndpoint.hostPort(
            host: .ipv4(.loopback),
            port: .any
        )

        let listener = try NWListener(using: parameters)
        lock.withLock {
            self.listener = listener
            self.handler = handler
            self.onRequest = onRequest
            self.onEvent = onEvent
            self.boundPort = 0
        }

        listener.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        listener.stateUpdateHandler = { [weak self] state in
            self?.handle(listenerState: state)
        }
        listener.start(queue: queue)

        let ready = try await withCheckedThrowingContinuation { continuation in
            let isAlreadyReady = lock.withLock { boundPort > 0 }
            if isAlreadyReady {
                let port = lock.withLock { boundPort }
                continuation.resume(returning: port)
                return
            }
            lock.withLock { self.readyContinuation = continuation }
            readyTimeoutTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                guard !Task.isCancelled else { return }
                self?.failWaiting(LocalServerError.readyTimeout)
            }
        }
        readyTimeoutTask?.cancel()
        readyTimeoutTask = nil
        return ready
    }

    func stop() {
        readyTimeoutTask?.cancel()
        readyTimeoutTask = nil

        let (oldListener, oldConnections, event) = lock.withLock {
            () -> (NWListener?, [NWConnection], (@Sendable (LocalServerEvent) -> Void)?) in
            let connections = Array(self.connections.values)
            let currentListener = self.listener
            let currentEvent = self.onEvent
            self.connections.removeAll()
            self.listener = nil
            self.handler = nil
            self.onRequest = nil
            self.onEvent = nil
            self.boundPort = 0
            return (currentListener, connections, currentEvent)
        }

        oldListener?.stateUpdateHandler = nil
        oldListener?.newConnectionHandler = nil
        oldListener?.cancel()
        for connection in oldConnections { connection.cancel() }
        event?(.stopped)

        let waiting = lock.withLock { () -> CheckedContinuation<UInt16, Error>? in
            let continuation = readyContinuation
            readyContinuation = nil
            return continuation
        }
        waiting?.resume(throwing: LocalServerError.readyTimeout)
    }

    // MARK: - Listener state

    private func handle(listenerState: NWListener.State) {
        switch listenerState {
        case .ready:
            let port = listener?.port?.rawValue ?? 0
            lock.withLock { boundPort = port }
            lock.withLock { onEvent }.flatMap { $0(.ready(port: port)) }
            let continuation = lock.withLock { () -> CheckedContinuation<UInt16, Error>? in
                let value = readyContinuation
                readyContinuation = nil
                return value
            }
            continuation?.resume(returning: port)

        case .failed(let error):
            failWaiting(error)

        case .cancelled:
            lock.withLock { onEvent }?(.cancelled)

        default:
            break
        }
    }

    private func failWaiting(_ error: Error) {
        let (continuation, event) = lock.withLock { () -> (CheckedContinuation<UInt16, Error>?, (@Sendable (LocalServerEvent) -> Void)?) in
            let value = readyContinuation
            readyContinuation = nil
            return (value, onEvent)
        }
        continuation?.resume(throwing: error)
        event?(.failed(error.localizedDescription))
    }

    // MARK: - Connections

    private func accept(_ connection: NWConnection) {
        let id = ObjectIdentifier(connection)
        lock.withLock { connections[id] = connection }
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed, .cancelled:
                self?.remove(id)
            default:
                break
            }
        }
        connection.start(queue: queue)
        receive(on: connection, buffer: Data())
    }

    private func remove(_ id: ObjectIdentifier) {
        _ = lock.withLock { connections.removeValue(forKey: id) }
    }

    private func receive(on connection: NWConnection, buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 16_384) { [weak self] content, _, isComplete, error in
            guard let self else { return }
            if error != nil {
                self.remove(ObjectIdentifier(connection))
                return
            }

            var data = buffer
            if let content { data.append(content) }

            switch Self.parse(data) {
            case .request(let request):
                self.handle(request, on: connection)
            case .badRequest:
                self.respond(on: connection, with: .error(status: 400, "Некоректний запит"))
            case .bodyTooLarge:
                self.respond(on: connection, with: .error(status: 413, "Тіло запиту надто велике"))
            case .incomplete:
                if isComplete {
                    self.respond(on: connection, with: .error(status: 400, "Неповний запит"))
                } else if data.count > Self.maxRequestBytes {
                    self.respond(on: connection, with: .error(status: 413, "Тіло запиту надто велике"))
                } else {
                    self.receive(on: connection, buffer: data)
                }
            }
        }
    }

    private enum ParseResult {
        case request(LocalHTTPRequest)
        case incomplete
        case badRequest
        case bodyTooLarge
    }

    private static func parse(_ data: Data) -> ParseResult {
        let separator = Data("\r\n\r\n".utf8)
        guard let separatorRange = data.range(of: separator) else {
            return data.count > maxHeaderBytes ? .badRequest : .incomplete
        }
        let headerEnd = separatorRange.upperBound
        guard separatorRange.lowerBound <= maxHeaderBytes else { return .badRequest }

        guard let headerText = String(data: data.subdata(in: 0..<separatorRange.lowerBound), encoding: .utf8) else {
            return .badRequest
        }
        let lines = headerText.split(separator: "\r\n", omittingEmptySubsequences: false)
        guard let first = lines.first else { return .badRequest }
        let parts = first.split(separator: " ")
        guard parts.count >= 2 else { return .badRequest }
        let pathString = String(parts[1])
        let method = String(parts[0]).uppercased()
        guard method == "GET" || method == "POST" else { return .badRequest }

        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            let pair = line.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
            guard pair.count == 2 else { continue }
            headers[String(pair[0]).lowercased()] = String(pair[1]).trimmingCharacters(in: .whitespaces)
        }

        let contentLength = Int(headers["content-length"] ?? "0") ?? 0
        guard contentLength >= 0 else { return .badRequest }
        guard contentLength <= maxRequestBytes else { return .bodyTooLarge }
        guard headerEnd + contentLength <= data.count else { return .incomplete }

        let components = URLComponents(string: pathString)
        var query: [String: String] = [:]
        for item in components?.queryItems ?? [] {
            query[item.name] = item.value ?? ""
        }
        let body = Data(data.subdata(in: headerEnd..<(headerEnd + contentLength)))

        return .request(LocalHTTPRequest(
            method: method,
            path: components?.path ?? pathString,
            query: query,
            headers: headers,
            body: body
        ))
    }

    private func handle(_ request: LocalHTTPRequest, on connection: NWConnection) {
        guard let host = request.headers["host"],
              host.hasPrefix("127.0.0.1") || host.hasPrefix("localhost")
        else {
            respond(on: connection, with: .error(status: 403, "Запит дозволено лише з loopback"))
            return
        }

        lock.withLock { onRequest }?()

        Task { [weak self] in
            guard let self,
                  let handler = self.lock.withLock({ self.handler })
            else { return }
            let response = await handler(request)
            self.respond(on: connection, with: response)
        }
    }

    private func respond(on connection: NWConnection, with response: LocalHTTPResponse) {
        let reason: String
        switch response.status {
        case 200: reason = "OK"
        case 400: reason = "Bad Request"
        case 403: reason = "Forbidden"
        case 404: reason = "Not Found"
        case 405: reason = "Method Not Allowed"
        case 409: reason = "Conflict"
        case 413: reason = "Payload Too Large"
        case 500: reason = "Internal Server Error"
        default: reason = "Response"
        }

        let headerLines = [
            "HTTP/1.1 \(response.status) \(reason)",
            "Content-Type: \(response.contentType)",
            "Content-Length: \(response.body.count)",
            "Cache-Control: no-store",
            "X-Content-Type-Options: nosniff",
            "Connection: close",
            "",
            ""
        ]
        var payload = Data(headerLines.joined(separator: "\r\n").utf8)
        payload.append(response.body)

        connection.send(content: payload, completion: .contentProcessed { [weak self] _ in
            self?.remove(ObjectIdentifier(connection))
            connection.cancel()
        })
    }
}
