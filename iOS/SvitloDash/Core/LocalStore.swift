import Foundation
import SwiftData

/// Єдине джерело істини — локальна база SwiftData всередині пісочниці додатка.
@MainActor
final class LocalStore {
    let container: ModelContainer

    var context: ModelContext { container.mainContext }

    init(inMemory: Bool = false) throws {
        let schema = Schema([DatasetEntity.self, LogEventEntity.self])
        let configuration = ModelConfiguration(
            schema: schema,
            isStoredInMemoryOnly: inMemory,
            allowsSave: true
        )
        container = try ModelContainer(for: schema, configurations: [configuration])
    }

    // MARK: - Datasets

    func allDatasets() -> [DatasetEntity] {
        let descriptor = FetchDescriptor<DatasetEntity>(
            sortBy: [SortDescriptor(\.createdAt, order: .reverse)]
        )
        return (try? context.fetch(descriptor)) ?? []
    }

    func activeDatasets() -> [DatasetEntity] {
        let predicate = #Predicate<DatasetEntity> { $0.isActive }
        let descriptor = FetchDescriptor<DatasetEntity>(
            predicate: predicate,
            sortBy: [SortDescriptor(\.createdAt, order: .reverse)]
        )
        return (try? context.fetch(descriptor)) ?? []
    }

    func activeDataset(_ kind: DatasetKind) -> DatasetEntity? {
        let predicate = #Predicate<DatasetEntity> { $0.isActive && $0.kindRaw == kind.rawValue }
        let descriptor = FetchDescriptor<DatasetEntity>(
            predicate: predicate,
            sortBy: [SortDescriptor(\.createdAt, order: .reverse)]
        )
        return try? context.fetch(descriptor).first
    }

    func isDatabaseReachable() -> Bool {
        var descriptor = FetchDescriptor<DatasetEntity>()
        descriptor.fetchLimit = 1
        return (try? context.fetchCount(descriptor)) != nil
    }

    @discardableResult
    func upsert(
        kind: DatasetKind,
        label: String,
        payload: Data,
        onDate: String?,
        generatedAt: String?,
        checksum: String? = nil,
        origin: DatasetOrigin,
        note: String? = nil
    ) -> DatasetEntity {
        let predicate = #Predicate<DatasetEntity> { $0.isActive && $0.kindRaw == kind.rawValue }
        let descriptor = FetchDescriptor<DatasetEntity>(predicate: predicate)
        if let existing = try? context.fetch(descriptor) {
            for dataset in existing { dataset.isActive = false }
        }

        let entity = DatasetEntity(
            kind: kind,
            label: label,
            onDate: onDate,
            generatedAt: generatedAt,
            payload: payload,
            checksum: checksum ?? DigestHelper.sha256(payload),
            origin: origin,
            isActive: true,
            note: note
        )
        context.insert(entity)
        save()
        return entity
    }

    func delete(_ dataset: DatasetEntity) {
        context.delete(dataset)
        save()
    }

    func deleteAllDatasets() {
        for dataset in allDatasets() { context.delete(dataset) }
        save()
    }

    // MARK: - Bundled seeds

    /// First launch: наповнює базу з локальних JSON-знімків, що входять у bundle.
    /// Повторні запуски нічого не перезаписують.
    @discardableResult
    func seedIfNeeded() -> Int {
        var inserted = 0
        for kind in DatasetKind.allCases {
            guard let fileName = kind.seedFileName else { continue }
            if activeDataset(kind) != nil { continue }
            guard let data = Self.bundledData(named: fileName) else { continue }

            var onDate: String?
            var generatedAt: String?
            var note: String?

            if let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                generatedAt = object["generated_at"] as? String
                onDate = object["on_date"] as? String
                if let regions = object["regions"] as? [[String: Any]] {
                    note = regions.first?["note"] as? String
                    if onDate == nil { onDate = regions.first?["date"] as? String }
                }
            }

            upsert(
                kind: kind,
                label: kind.label,
                payload: data,
                onDate: onDate,
                generatedAt: generatedAt,
                origin: .seed,
                note: note
            )
            inserted += 1
        }
        return inserted
    }

    /// Повертає вбудовані знімки як активні, видаляючи імпортовані копії.
    @discardableResult
    func restoreBundledSeeds() -> Int {
        for dataset in allDatasets() where dataset.origin == .user {
            context.delete(dataset)
        }
        save()
        return seedIfNeeded()
    }

    static func bundledData(named fileName: String) -> Data? {
        if let url = Bundle.main.url(
            forResource: (fileName as NSString).deletingPathExtension,
            withExtension: "json",
            subdirectory: "Seeds"
        ), let data = try? Data(contentsOf: url) {
            return data
        }
        if let url = Bundle.main.url(forResource: fileName, withExtension: nil),
           let data = try? Data(contentsOf: url) {
            return data
        }
        return nil
    }

    // MARK: - Logs

    func recentLogs(limit: Int = 150) -> [LogEntry] {
        let descriptor = FetchDescriptor<LogEventEntity>(
            sortBy: [SortDescriptor(\.timestamp, order: .reverse)]
        )
        var fetch = descriptor
        fetch.fetchLimit = limit
        let entities = (try? context.fetch(fetch)) ?? []
        return entities.map {
            LogEntry(
                id: $0.id,
                timestamp: $0.timestamp,
                level: $0.level,
                component: $0.component,
                message: $0.message
            )
        }
    }

    @discardableResult
    func appendLog(level: LogLevel, component: String, message: String) -> LogEntry {
        let entry = LogEventEntity(level: level, component: component, message: message)
        context.insert(entry)
        save()

        let all = (try? context.fetch(FetchDescriptor<LogEventEntity>())) ?? []
        if all.count > 200 {
            let oldest = all.sorted { $0.timestamp < $1.timestamp }.prefix(all.count - 200)
            for entity in oldest { context.delete(entity) }
            save()
        }

        return LogEntry(
            id: entry.id,
            timestamp: entry.timestamp,
            level: entry.level,
            component: entry.component,
            message: entry.message
        )
    }

    func clearLogs() {
        for entity in (try? context.fetch(FetchDescriptor<LogEventEntity>())) ?? [] {
            context.delete(entity)
        }
        save()
    }

    func criticalErrorCount(since: Date) -> Int {
        let predicate = #Predicate<LogEventEntity> {
            $0.levelRaw == "error" && $0.timestamp >= since
        }
        return (try? context.fetchCount(FetchDescriptor<LogEventEntity>(predicate: predicate))) ?? 0
    }

    private func save() {
        guard context.hasChanges else { return }
        do {
            try context.save()
        } catch {
            // Не даємо помилці зберегтися в тому ж контексті, який зламався.
            context.rollback()
        }
    }
}
