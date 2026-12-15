import XCTest
@testable import SvitloDash

@MainActor
final class LocalDataTests: XCTestCase {
    func testStoreSeedsBundledDataOnlyOnce() throws {
        let store = try LocalStore(inMemory: true)

        let first = store.seedIfNeeded()
        let second = store.seedIfNeeded()

        XCTAssertEqual(first, 7)
        XCTAssertEqual(second, 0)
        XCTAssertEqual(store.activeDatasets().count, 7)
        XCTAssertTrue(store.isDatabaseReachable())
        XCTAssertTrue(store.activeDatasets().allSatisfy { $0.origin == .seed })
        XCTAssertTrue(store.activeDatasets().allSatisfy { !$0.checksum.isEmpty })
    }

    func testRepositoryDecodesEveryBundledFormat() throws {
        let store = try LocalStore(inMemory: true)
        store.seedIfNeeded()
        let logger = LogStore()
        logger.configure(with: store)
        let repository = ScheduleRepository()
        repository.configure(store: store, logger: logger)

        XCTAssertFalse(repository.regions.isEmpty)
        XCTAssertNotNil(repository.snapshot(.core))
        XCTAssertNotNil(repository.snapshot(.tomorrow))
        XCTAssertNotNil(repository.snapshot(.alertsQueues))
        XCTAssertNotNil(repository.snapshot(.yasno))
        XCTAssertNotNil(repository.snapshot(.cek))
        XCTAssertNotNil(repository.emergencySnapshot())
        XCTAssertFalse(repository.compactQueues().isEmpty)
        XCTAssertFalse(repository.emergencyReport().areas.isEmpty)

        let kyivQueues = repository.queueOptions(
            regionSlug: "kyiv-region", kind: .kyivCompact
        )
        XCTAssertFalse(kyivQueues.isEmpty)

        let segments = repository.segments(
            regionSlug: "kyiv-region",
            queueNumber: kyivQueues.first!,
            kind: .kyivCompact,
            day: 0
        )
        XCTAssertEqual(segments.reduce(0) { $0 + $1.duration }, 1_440)
        XCTAssertTrue(logger.entries.allSatisfy { $0.level != .error })
    }

    func testImportExportRoundTripAndChecksumValidation() throws {
        let store = try LocalStore(inMemory: true)
        store.seedIfNeeded()
        let logger = LogStore()
        logger.configure(with: store)
        let service = ImportExportService()
        service.configure(store: store, logger: logger)

        let archive = try service.archiveData()
        let report = try service.importData(archive)

        XCTAssertEqual(report.importedCount, 7)
        XCTAssertEqual(store.activeDatasets().count, 7)
        XCTAssertTrue(store.activeDatasets().allSatisfy { $0.origin == .user })

        var object = try XCTUnwrap(
            JSONSerialization.jsonObject(with: archive) as? [String: Any]
        )
        object["checksum"] = "deadbeef"
        let tampered = try JSONSerialization.data(withJSONObject: object)

        XCTAssertThrowsError(try service.importData(tampered)) { error in
            XCTAssertEqual(
                error.localizedDescription,
                ImportError.checksumMismatch.errorDescription
            )
        }
    }

    func testLoopbackClientNeverAttemptsExternalRequest() async {
        let client = LoopbackClient()
        _ = await client.probe(port: 1)

        XCTAssertEqual(
            client.externalAttemptCount, 0,
            "Клієнт не має жодного разу звертатися поза 127.0.0.1"
        )
    }

    func testLogsArePersistedAndBounded() throws {
        let store = try LocalStore(inMemory: true)
        for index in 0..<230 {
            store.appendLog(level: .info, component: "Test", message: "record-\(index)")
        }

        let entries = store.recentLogs(limit: 500)
        XCTAssertEqual(entries.count, 200)
        XCTAssertEqual(entries.first?.message, "record-229")
        XCTAssertEqual(entries.last?.message, "record-30")
    }
}
