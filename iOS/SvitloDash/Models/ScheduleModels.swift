import Foundation

// MARK: - Wire models

/// Один інтервал графіка. Час у вихідних даних подано рядками `HH:MM`,
/// кінцева межа дня може бути `24:00` (перетворюється на 1440 хвилин).
struct ScheduleSlot: Codable, Sendable, Equatable {
    let time: String?
    let power: Bool
    let from: String
    let to: String
    let current: Bool?
    let supplier: String?

    var startMinutes: Int { TimeParser.minutes(from) ?? 0 }
    var endMinutes: Int { TimeParser.minutes(to) ?? 1_440 }
}

struct ScheduleQueue: Codable, Sendable, Equatable {
    let queue: String
    let updated: String?
    let slots: [ScheduleSlot]
    let supplier: String?

    var id: String { queue }
}

struct SupplierSummary: Codable, Sendable, Equatable {
    let id: Int?
    let name: String
    let slug: String?
    let queues: Int?
}

struct ScheduleRegion: Codable, Sendable, Equatable {
    let slug: String
    let name: String
    let url: String?
    let date: String?
    let published: Bool?
    let onDate: String?
    let note: String?
    let queues: [ScheduleQueue]
    let suppliers: [SupplierSummary]?

    private enum CodingKeys: String, CodingKey {
        case slug, name, url, date, published, note, queues, suppliers
        case onDate = "on_date"
    }
}

/// Знімок у форматі bezsvitla / alerts.energy / Yasno / ЦЕК.
struct ScheduleSnapshot: Codable, Sendable, Equatable {
    let generatedAt: String?
    let onDate: String?
    let source: String?
    let regions: [ScheduleRegion]

    private enum CodingKeys: String, CodingKey {
        case source, regions
        case generatedAt = "generated_at"
        case onDate = "on_date"
    }
}

struct EmergencyArea: Codable, Sendable, Equatable {
    let name: String
    let slug: String
    let katottg: String?
}

struct Emergency: Codable, Sendable, Equatable {
    let katottg: String
    let level: Int?
    let type: String?
    let start: String?
    let end: String?
}

struct EmergencySnapshot: Codable, Sendable, Equatable {
    let generatedAt: String?
    let regions: [EmergencyArea]
    let emergencies: [Emergency]

    private enum CodingKeys: String, CodingKey {
        case regions, emergencies
        case generatedAt = "generated_at"
    }
}

/// Компактний формат Kyiv region: `d` — інтервали відключень у хвилинах.
struct CompactInterval: Codable, Sendable, Equatable {
    let s: Int
    let e: Int
    let t: String?
}

struct CompactQueue: Codable, Sendable, Equatable {
    let id: String?
    let n: String
    let c: Int64?
    let d: [String: [CompactInterval]]
}

// MARK: - Derived, display-ready models

struct RegionSummary: Identifiable, Hashable, Codable, Sendable {
    let slug: String
    let name: String
    var kinds: [DatasetKind]

    var id: String { slug }
}

struct QueueStatus: Codable, Sendable, Equatable {
    let hasPower: Bool
    let changeAt: Date?
    let secondsToChange: TimeInterval?
    let slotStart: Date?
    let slotEnd: Date?
    let isHistorical: Bool
    let slotMinutes: Int
    let elapsedMinutes: Int

    var title: String { hasPower ? "Світло є" : "Світла немає" }
    var symbolName: String { hasPower ? "bolt.fill" : "bolt.slash.fill" }
}

struct QueueChange: Identifiable, Codable, Sendable, Equatable {
    let id: String
    let at: Date
    let hasPower: Bool

    var symbolName: String { hasPower ? "bolt.fill" : "bolt.slash.fill" }
    var label: String { hasPower ? "Світло повернеться" : "Відключать" }
}

struct ResolvedSlot: Identifiable, Codable, Sendable, Equatable {
    let id: String
    let start: Date
    let end: Date
    let hasPower: Bool
    let raw: String?

    var durationMinutes: Int {
        max(0, Int(end.timeIntervalSince(start) / 60))
    }
}

struct EmergencyReport: Codable, Sendable, Equatable {
    let generatedAt: String?
    let activeCount: Int
    let areas: [EmergencyAreaReport]

    struct EmergencyAreaReport: Identifiable, Codable, Sendable, Equatable {
        let slug: String
        let name: String
        let level: Int
        let since: String?

        var id: String { slug }
    }
}

// MARK: - Time parsing

enum TimeParser {
    /// `24:00` — легітимна кінцева межа доби, тому повертає 1440.
    static func minutes(_ text: String) -> Int? {
        let parts = text.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2,
              let hours = Int(parts[0]),
              let mins = Int(parts[1]),
              (0...24).contains(hours),
              (0...59).contains(mins),
              hours < 24 || mins == 0
        else { return nil }
        return hours * 60 + mins
    }
}
