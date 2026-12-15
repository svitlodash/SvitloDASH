import Foundation
import Observation

enum ImportError: LocalizedError {
    case tooLarge
    case malformedArchive
    case unsupportedVersion(Int)
    case checksumMismatch
    case emptyArchive
    case invalidDataset(String, String)

    var errorDescription: String? {
        switch self {
        case .tooLarge: "Архів перевищує 20 МБ."
        case .malformedArchive: "Файл не є архівом СвітлоДаш або пошкоджений."
        case .unsupportedVersion(let version): "Версія архіву \(version) не підтримується."
        case .checksumMismatch: "Контрольна сума не збіглася — дані змінено або пошкоджено."
        case .emptyArchive: "В архіві немає наборів даних."
        case .invalidDataset(let label, let reason): "Набір «\(label)» відхилено: \(reason)."
        }
    }
}

struct ImportReport: Codable, Sendable {
    let importedCount: Int
    let labels: [String]
    let checksum: String
}

/// Імпорт/експорт у власному JSON-форматі, повністю локальний.
/// Цілісність перевіряється SHA-256 без будь-яких ключів і серверів.
@MainActor
final class ImportExportService {
    private static let format = "svitlodash-archive"
    private static let version = 1
    private static let maxBytes = 20 * 1024 * 1024

    private weak var store: LocalStore?
    private weak var logger: LogStore?

    func configure(store: LocalStore, logger: LogStore) {
        self.store = store
        self.logger = logger
    }

    func archiveData() throws -> Data {
        guard let store else { throw ImportError.malformedArchive }
        let datasets = store.activeDatasets().sorted {
            $0.kind.rawValue < $1.kind.rawValue
        }
        guard !datasets.isEmpty else { throw ImportError.emptyArchive }

        var exported: [[String: Any]] = []
        for dataset in datasets {
            let payload = try JSONSerialization.jsonObject(with: dataset.payload)
            var row: [String: Any] = [
                "kind": dataset.kind.rawValue,
                "label": dataset.label,
                "payload": payload
            ]
            if let onDate = dataset.onDate { row["onDate"] = onDate }
            if let generatedAt = dataset.generatedAt { row["generatedAt"] = generatedAt }
            if let note = dataset.note { row["note"] = note }
            exported.append(row)
        }

        let canonical = try JSONSerialization.data(
            withJSONObject: exported,
            options: [.sortedKeys, .withoutEscapingSlashes]
        )
        let archive: [String: Any] = [
            "format": Self.format,
            "version": Self.version,
            "exportedAt": ISO8601DateFormatter().string(from: Date()),
            "checksum": DigestHelper.sha256(canonical),
            "datasets": exported
        ]
        return try JSONSerialization.data(
            withJSONObject: archive,
            options: [.sortedKeys, .withoutEscapingSlashes]
        )
    }

    @discardableResult
    func importData(_ data: Data) throws -> ImportReport {
        guard let store else { throw ImportError.malformedArchive }
        guard data.count <= Self.maxBytes else { throw ImportError.tooLarge }

        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let format = object["format"] as? String, format == Self.format,
              let version = object["version"] as? Int
        else { throw ImportError.malformedArchive }
        guard version == Self.version else { throw ImportError.unsupportedVersion(version) }

        guard let items = object["datasets"] as? [[String: Any]], !items.isEmpty else {
            throw ImportError.emptyArchive
        }

        let canonical = try JSONSerialization.data(
            withJSONObject: items,
            options: [.sortedKeys, .withoutEscapingSlashes]
        )
        guard DigestHelper.sha256(canonical) == object["checksum"] as? String else {
            throw ImportError.checksumMismatch
        }

        for item in items {
            guard let rawKind = item["kind"] as? String,
                  let kind = DatasetKind(rawValue: rawKind)
            else { throw ImportError.invalidDataset("невідомий", "невідомий тип набору") }
            guard let payload = item["payload"] else {
                throw ImportError.invalidDataset(rawKind, "відсутні дані")
            }
            guard Self.isValid(payload: payload, for: kind) else {
                throw ImportError.invalidDataset(rawKind, "неправильна структура JSON")
            }
        }

        var labels: [String] = []
        for item in items {
            let kind = DatasetKind(rawValue: item["kind"] as? String ?? "custom") ?? .custom
            guard let payload = item["payload"] else {
                throw ImportError.invalidDataset(kind.label, "відсутні дані")
            }
            let payloadData = try JSONSerialization.data(
                withJSONObject: payload,
                options: [.sortedKeys, .withoutEscapingSlashes]
            )
            store.upsert(
                kind: kind,
                label: item["label"] as? String ?? kind.label,
                payload: payloadData,
                onDate: item["onDate"] as? String,
                generatedAt: item["generatedAt"] as? String,
                origin: .user,
                note: item["note"] as? String
            )
            labels.append(kind.label)
        }

        let report = ImportReport(
            importedCount: items.count,
            labels: labels,
            checksum: DigestHelper.sha256(canonical)
        )
        logger?.info("Import", "Імпортовано наборів: \(items.count)")
        return report
    }

    private static func isValid(payload: Any, for kind: DatasetKind) -> Bool {
        if let object = payload as? [String: Any] {
            if object["regions"] is [[String: Any]] {
                if kind == .emergencies { return object["emergencies"] is [[String: Any]] }
                return true
            }
            return false
        }
        if let array = payload as? [[String: Any]] {
            return kind == .kyivCompact && array.allSatisfy {
                $0["n"] is String && $0["d"] is [String: Any]
            }
        }
        return false
    }
}
