import Foundation
import Observation

@MainActor
@Observable
final class LogStore {
    private(set) var entries: [LogEntry] = []

    private weak var store: LocalStore?
    private let maxInMemory = 120

    func configure(with store: LocalStore) {
        self.store = store
        entries = store.recentLogs(limit: maxInMemory)
    }

    func log(_ level: LogLevel, _ component: String, _ message: String) {
        let entry = store?.appendLog(level: level, component: component, message: message)
            ?? LogEntry(
                id: UUID(),
                timestamp: Date(),
                level: level,
                component: component,
                message: message
            )
        entries.insert(entry, at: 0)
        if entries.count > maxInMemory { entries.removeLast(entries.count - maxInMemory) }
    }

    func info(_ component: String, _ message: String) {
        log(.info, component, message)
    }

    func warning(_ component: String, _ message: String) {
        log(.warning, component, message)
    }

    func error(_ component: String, _ message: String) {
        log(.error, component, message)
    }

    func refresh() {
        guard let store else { return }
        entries = store.recentLogs(limit: maxInMemory)
    }

    func clear() {
        store?.clearLogs()
        entries.removeAll()
    }
}
