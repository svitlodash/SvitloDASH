import Foundation

enum HealthStatus: String, Sendable, CaseIterable, Comparable {
    case ok
    case warning
    case critical

    private var rank: Int {
        switch self {
        case .ok: 0
        case .warning: 1
        case .critical: 2
        }
    }

    static func < (lhs: HealthStatus, rhs: HealthStatus) -> Bool {
        lhs.rank < rhs.rank
    }

    var label: String {
        switch self {
        case .ok: "Норма"
        case .warning: "Увага"
        case .critical: "Помилка"
        }
    }

    var symbolName: String {
        switch self {
        case .ok: "checkmark.circle.fill"
        case .warning: "exclamationmark.triangle.fill"
        case .critical: "xmark.circle.fill"
        }
    }
}

struct HealthCheck: Identifiable, Sendable, Equatable {
    let id: String
    let title: String
    let detail: String
    let status: HealthStatus
    let symbolName: String
}

struct ResourceSnapshot: Sendable, Equatable {
    let residentBytes: UInt64
    let availableBytes: UInt64?
    let cpuSeconds: Double
    let cpuFraction: Double?
    let uptime: TimeInterval
    let sampledAt: Date

    static let empty = ResourceSnapshot(
        residentBytes: 0,
        availableBytes: nil,
        cpuSeconds: 0,
        cpuFraction: nil,
        uptime: 0,
        sampledAt: Date()
    )

    var residentMB: String {
        String(format: "%.1f МБ", Double(residentBytes) / 1_048_576)
    }

    var availableMB: String {
        guard let availableBytes else { return "н/д" }
        return String(format: "%.0f МБ", Double(availableBytes) / 1_048_576)
    }

    var cpuPercent: String {
        guard let cpuFraction else { return "н/д" }
        return String(format: "%.1f %%", cpuFraction * 100)
    }
}
