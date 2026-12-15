import Foundation
import SwiftData

enum DatasetKind: String, Codable, CaseIterable, Sendable, Identifiable {
    case core
    case tomorrow
    case alertsQueues
    case yasno
    case cek
    case emergencies
    case kyivCompact
    case custom

    var id: String { rawValue }

    var label: String {
        switch self {
        case .core: "bezsvitla.com.ua"
        case .tomorrow: "Графік на завтра"
        case .alertsQueues: "alerts.energy (черги)"
        case .yasno: "Yasno"
        case .cek: "ЦЕК"
        case .emergencies: "Аварійні відключення"
        case .kyivCompact: "Kyiv region (компактний)"
        case .custom: "Імпортований набір"
        }
    }

    var shortLabel: String {
        switch self {
        case .core: "OSG"
        case .tomorrow: "Завтра"
        case .alertsQueues: "alerts"
        case .yasno: "Yasno"
        case .cek: "ЦЕК"
        case .emergencies: "Аварії"
        case .kyivCompact: "Kyiv"
        case .custom: "Власний"
        }
    }

    var symbolName: String {
        switch self {
        case .core: "bolt.circle"
        case .tomorrow: "calendar.badge.clock"
        case .alertsQueues: "waveform.path.ecg"
        case .yasno: "lightbulb"
        case .cek: "building.2"
        case .emergencies: "exclamationmark.triangle"
        case .kyivCompact: "square.grid.3x3"
        case .custom: "tray.and.arrow.down"
        }
    }

    /// Ім'я файлу у Bundle.main для вбудованого знімка.
    var seedFileName: String? {
        switch self {
        case .core: "schedules.json"
        case .tomorrow: "schedules.tomorrow.json"
        case .alertsQueues: "schedules.alertsq.json"
        case .yasno: "schedules.yasno.json"
        case .cek: "schedules.cek.json"
        case .emergencies: "schedules.alerts.json"
        case .kyivCompact: "kyiv_region_custom.json"
        case .custom: nil
        }
    }
}

enum DatasetOrigin: String, Codable, Sendable {
    case seed
    case user

    var label: String {
        switch self {
        case .seed: "Вбудований"
        case .user: "Імпортований"
        }
    }
}

@Model
final class DatasetEntity {
    var id: UUID
    var kindRaw: String
    var label: String
    var onDate: String?
    var generatedAt: String?
    var createdAt: Date
    var payload: Data
    var checksum: String
    var originRaw: String
    var isActive: Bool
    var note: String?

    init(
        id: UUID = UUID(),
        kind: DatasetKind,
        label: String,
        onDate: String? = nil,
        generatedAt: String? = nil,
        createdAt: Date = Date(),
        payload: Data,
        checksum: String,
        origin: DatasetOrigin,
        isActive: Bool = true,
        note: String? = nil
    ) {
        self.id = id
        self.kindRaw = kind.rawValue
        self.label = label
        self.onDate = onDate
        self.generatedAt = generatedAt
        self.createdAt = createdAt
        self.payload = payload
        self.checksum = checksum
        self.originRaw = origin.rawValue
        self.isActive = isActive
        self.note = note
    }

    var kind: DatasetKind { DatasetKind(rawValue: kindRaw) ?? .custom }
    var origin: DatasetOrigin { DatasetOrigin(rawValue: originRaw) ?? .user }

    var byteCount: Int { payload.count }

    var dateLabel: String {
        onDate ?? generatedAt ?? createdAt.formatted(date: .abbreviated, time: .shortened)
    }
}

enum LogLevel: String, Codable, Sendable, CaseIterable {
    case info
    case warning
    case error
}

@Model
final class LogEventEntity {
    var id: UUID
    var timestamp: Date
    var levelRaw: String
    var component: String
    var message: String

    init(
        id: UUID = UUID(),
        timestamp: Date = Date(),
        level: LogLevel,
        component: String,
        message: String
    ) {
        self.id = id
        self.timestamp = timestamp
        self.levelRaw = level.rawValue
        self.component = component
        self.message = message
    }

    var level: LogLevel { LogLevel(rawValue: levelRaw) ?? .info }
}

struct LogEntry: Identifiable, Sendable, Equatable {
    let id: UUID
    let timestamp: Date
    let level: LogLevel
    let component: String
    let message: String
}
