import Foundation

/// Маршрутизатор локального API. Викликається сервером на MainActor,
/// тому вся логіка працює з тими самими об'єктами, що й інтерфейс.
@MainActor
enum APIRouter {
    static func handle(
        _ request: LocalHTTPRequest,
        repository: ScheduleRepository,
        importer: ImportExportService,
        port: UInt16,
        state: String,
        requests: Int
    ) -> LocalHTTPResponse {
        switch (request.method, request.path) {
        case ("GET", "/health"):
            return .json([
                "status": "ok",
                "service": "SvitloDash",
                "loopbackOnly": true,
                "port": port,
                "state": state,
                "requestsServed": requests
            ])

        case ("GET", "/api/regions"):
            return encoded(repository.regions)

        case ("GET", "/api/state"):
            return .json([
                "server": state,
                "port": port,
                "datasets": repository.datasets.count,
                "regions": repository.regions.count,
                "requestsServed": requests,
                "offlineOnly": true
            ])

        case ("GET", "/api/datasets"):
            let rows: [[String: Any]] = repository.datasets.map {
                [
                    "kind": $0.kind.rawValue,
                    "label": $0.label,
                    "onDate": $0.onDate as Any,
                    "generatedAt": $0.generatedAt as Any,
                    "bytes": $0.byteCount,
                    "checksum": $0.checksum,
                    "origin": $0.origin.rawValue
                ]
            }
            return .json(["datasets": rows])

        case ("GET", "/api/schedule"):
            guard let rawKind = request.query["kind"],
                  let kind = DatasetKind(rawValue: rawKind),
                  let snapshot = repository.snapshot(kind)
            else {
                return .error(status: 404, "Набір графіка не знайдено")
            }
            guard let slug = request.query["region"] else {
                return encoded(snapshot.value)
            }
            guard let region = snapshot.value.regions.first(where: { $0.slug == slug }) else {
                return .error(status: 404, "Регіон не знайдено")
            }
            return encoded(region)

        case ("GET", "/api/queue"):
            guard let slug = request.query["region"],
                  let queueNumber = request.query["queue"],
                  let rawKind = request.query["kind"],
                  let kind = DatasetKind(rawValue: rawKind)
            else {
                return .error(status: 400, "Потрібні параметри region, queue та kind")
            }
            let segments = repository.segments(
                regionSlug: slug, queueNumber: queueNumber, kind: kind
            )
            guard !segments.isEmpty else {
                return .error(status: 404, "Чергу або графік не знайдено")
            }
            let dateText = repository.datasetDate(kind)
            let reference = ScheduleEngine.reference(for: dateText)
            return encoded(QueueAPIResponse(
                region: slug,
                queue: queueNumber,
                date: dateText,
                historical: reference.isHistorical,
                status: ScheduleEngine.status(
                    for: segments,
                    at: reference.date,
                    isHistorical: reference.isHistorical
                ),
                changes: ScheduleEngine.changes(for: segments, after: reference.date),
                slots: ScheduleEngine.resolvedSlots(for: segments, on: reference.date)
            ))

        case ("GET", "/api/emergencies"):
            return encoded(repository.emergencyReport())

        case ("GET", "/api/export"):
            do {
                return .rawJSON(try importer.archiveData())
            } catch {
                return .error(status: 500, error.localizedDescription)
            }

        case ("POST", "/api/import"):
            do {
                let report = try importer.importData(request.body)
                repository.reload()
                return encoded(report)
            } catch {
                return .error(status: 409, error.localizedDescription)
            }

        default:
            return .error(status: 404, "Шлях не знайдено")
        }
    }

    private static func encoded<T: Encodable>(_ value: T, status: Int = 200) -> LocalHTTPResponse {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(value) else {
            return .error(status: 500, "Не вдалося серіалізувати відповідь")
        }
        return .rawJSON(data, status: status)
    }
}

struct QueueAPIResponse: Codable, Sendable {
    let region: String
    let queue: String
    let date: String?
    let historical: Bool
    let status: QueueStatus
    let changes: [QueueChange]
    let slots: [ResolvedSlot]
}
