import Foundation
import Observation
import SwiftData

/// Кеш роз кодованих локальних наборів. Джерело даних — тільки SwiftData
/// та вбудовані у bundle JSON; жодного зовнішнього запиту.
@MainActor
@Observable
final class ScheduleRepository {
    private(set) var datasets: [DatasetEntity] = []
    private(set) var regions: [RegionSummary] = []

    private weak var store: LocalStore?
    private weak var logger: LogStore?

    private var snapshots: [UUID: ScheduleSnapshot] = [:]
    private var emergencies: [UUID: EmergencySnapshot] = [:]
    private var compact: [UUID: [CompactQueue]] = [:]

    func configure(store: LocalStore, logger: LogStore) {
        self.store = store
        self.logger = logger
        reload()
    }

    func reload() {
        guard let store else { return }
        datasets = store.activeDatasets()
        snapshots.removeAll()
        emergencies.removeAll()
        compact.removeAll()

        for dataset in datasets {
            do {
                switch dataset.kind {
                case .core, .tomorrow, .alertsQueues, .yasno, .cek:
                    snapshots[dataset.id] = try JSONDecoder().decode(
                        ScheduleSnapshot.self, from: dataset.payload
                    )
                case .emergencies:
                    emergencies[dataset.id] = try JSONDecoder().decode(
                        EmergencySnapshot.self, from: dataset.payload
                    )
                case .kyivCompact:
                    compact[dataset.id] = try JSONDecoder().decode(
                        [CompactQueue].self, from: dataset.payload
                    )
                case .custom:
                    // Власний набір може мати будь-який із відомих форматів.
                    if let snapshot = try? JSONDecoder().decode(ScheduleSnapshot.self, from: dataset.payload) {
                        snapshots[dataset.id] = snapshot
                    } else if let emergency = try? JSONDecoder().decode(EmergencySnapshot.self, from: dataset.payload) {
                        emergencies[dataset.id] = emergency
                    } else if let queues = try? JSONDecoder().decode([CompactQueue].self, from: dataset.payload) {
                        compact[dataset.id] = queues
                    } else {
                        logger?.warning("Parser", "Не вдалося визначити формат набору «\(dataset.label)»")
                    }
                }
            } catch {
                logger?.error(
                    "Parser",
                    "Пошкоджено набір «\(dataset.label)»: \(error.localizedDescription)"
                )
            }
        }
        rebuildRegions()
    }

    func clearMemoryCache() {
        snapshots.removeAll(keepingCapacity: false)
        emergencies.removeAll(keepingCapacity: false)
        compact.removeAll(keepingCapacity: false)
        reload()
        logger?.info("Memory", "Кеш графіків звільнено за сигналом системи")
    }

    func dataset(_ kind: DatasetKind) -> DatasetEntity? {
        datasets.first { $0.kind == kind }
    }

    func snapshot(_ kind: DatasetKind) -> (dataset: DatasetEntity, value: ScheduleSnapshot)? {
        guard let dataset = dataset(kind), let value = snapshots[dataset.id] else { return nil }
        return (dataset, value)
    }

    func emergencySnapshot() -> (dataset: DatasetEntity, value: EmergencySnapshot)? {
        guard let dataset = dataset(.emergencies), let value = emergencies[dataset.id] else { return nil }
        return (dataset, value)
    }

    func compactQueues() -> [CompactQueue] {
        guard let dataset = dataset(.kyivCompact) else { return [] }
        return compact[dataset.id] ?? []
    }

    func emergencyReport() -> EmergencyReport {
        ScheduleEngine.emergencyReport(from: emergencySnapshot()?.value)
    }

    // MARK: - Regions and queues

    private static let preferredKinds: [DatasetKind] = [
        .core, .alertsQueues, .yasno, .cek, .tomorrow, .custom
    ]

    private func rebuildRegions() {
        var result: [String: RegionSummary] = [:]

        for kind in Self.preferredKinds {
            guard let snapshot = snapshot(kind)?.value else { continue }
            for region in snapshot.regions where !region.queues.isEmpty {
                if var existing = result[region.slug] {
                    if !existing.kinds.contains(kind) { existing.kinds.append(kind) }
                    result[region.slug] = existing
                } else {
                    result[region.slug] = RegionSummary(
                        slug: region.slug,
                        name: region.name,
                        kinds: [kind]
                    )
                }
            }
        }

        if !compactQueues().isEmpty {
            result["kyiv-region"] = RegionSummary(
                slug: "kyiv-region",
                name: "Київська область (GPV)",
                kinds: [.kyivCompact]
            )
        }

        regions = result.values.sorted {
            $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
    }

    func region(slug: String) -> ScheduleRegion? {
        for kind in Self.preferredKinds {
            if let region = snapshot(kind)?.value.regions.first(where: { $0.slug == slug }),
               !region.queues.isEmpty {
                return region
            }
        }
        return nil
    }

    func regionName(slug: String) -> String {
        region(slug: slug)?.name ?? regions.first { $0.slug == slug }?.name ?? slug
    }

    func queueOptions(regionSlug: String, kind: DatasetKind) -> [String] {
        if kind == .kyivCompact {
            return compactQueues().map(\.n).sorted { $0.compare($1, options: .numeric) == .orderedAscending }
        }
        guard let region = snapshot(kind)?.value.regions.first(where: { $0.slug == regionSlug }) else {
            return []
        }
        return region.queues.map(\.queue).sorted { $0.compare($1, options: .numeric) == .orderedAscending }
    }

    func queue(regionSlug: String, queueNumber: String, kind: DatasetKind) -> ScheduleQueue? {
        guard let region = snapshot(kind)?.value.regions.first(where: { $0.slug == regionSlug }) else {
            return nil
        }
        return region.queues.first { $0.queue == queueNumber }
    }

    func segments(regionSlug: String, queueNumber: String, kind: DatasetKind, day: Int = 0) -> [ScheduleEngine.Segment] {
        if kind == .kyivCompact {
            return ScheduleEngine.segments(
                from: compactQueues(), queueNumber: queueNumber, day: day
            )
        }
        guard let queue = queue(regionSlug: regionSlug, queueNumber: queueNumber, kind: kind) else {
            return []
        }
        return ScheduleEngine.segments(from: queue.slots)
    }

    func datasetDate(_ kind: DatasetKind) -> String? {
        snapshot(kind)?.dataset.onDate ?? dataset(kind)?.onDate
    }

    func hasData(for regionSlug: String, kind: DatasetKind) -> Bool {
        if kind == .kyivCompact { return !compactQueues().isEmpty }
        return snapshot(kind)?.value.regions.contains { $0.slug == regionSlug && !$0.queues.isEmpty } ?? false
    }
}
