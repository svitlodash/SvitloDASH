import XCTest
@testable import SvitloDash

@MainActor
final class ScheduleEngineTests: XCTestCase {
    func testTimeParserAcceptsEndOfDayButRejectsInvalidTime() {
        XCTAssertEqual(TimeParser.minutes("00:00"), 0)
        XCTAssertEqual(TimeParser.minutes("07:05"), 425)
        XCTAssertEqual(TimeParser.minutes("24:00"), 1_440)
        XCTAssertNil(TimeParser.minutes("24:01"))
        XCTAssertNil(TimeParser.minutes("25:00"))
        XCTAssertNil(TimeParser.minutes("12:60"))
        XCTAssertNil(TimeParser.minutes("not-a-time"))
    }

    func testSegmentsFillGapsWithOppositePowerState() {
        let slots = [
            slot("01:00", "03:00", power: false),
            slot("03:00", "05:00", power: true),
            slot("20:00", "21:00", power: false)
        ]

        let segments = ScheduleEngine.segments(from: slots)

        XCTAssertEqual(segments.count, 4)
        XCTAssertEqual(segments.map(\.start), [0, 60, 180, 1_200])
        XCTAssertEqual(segments.map(\.end), [60, 180, 1_200, 1_440])
        XCTAssertEqual(segments.map(\.hasPower), [true, false, true, false])
        XCTAssertEqual(segments.reduce(0) { $0 + $1.duration }, 1_440)
    }

    func testStatusFindsCurrentStateAndNextChange() {
        let segments = ScheduleEngine.segments(from: [
            slot("01:00", "03:00", power: false),
            slot("03:00", "05:00", power: true),
            slot("20:00", "21:00", power: false)
        ])
        let day = ScheduleEngine.date(from: "2026-10-19")!
        let reference = day.addingTimeInterval(2 * 3_600)

        let status = ScheduleEngine.status(
            for: segments,
            at: reference,
            now: reference,
            isHistorical: true
        )

        XCTAssertFalse(status.hasPower)
        XCTAssertTrue(status.isHistorical)
        if let changeAt = status.changeAt {
            XCTAssertEqual(changeAt.timeIntervalSince(day), 10_800, accuracy: 1)
        } else {
            XCTFail("Очікувана зміна стану не знайдена")
        }
        XCTAssertEqual(status.slotMinutes, 120)
        XCTAssertEqual(status.elapsedMinutes, 60)
    }

    func testChangesAreSortedAndLimited() {
        let segments = ScheduleEngine.segments(from: [
            slot("01:00", "03:00", power: false),
            slot("03:00", "05:00", power: true),
            slot("20:00", "21:00", power: false)
        ])
        let day = ScheduleEngine.date(from: "2026-10-19")!

        let changes = ScheduleEngine.changes(for: segments, after: day, limit: 3)

        XCTAssertEqual(changes.count, 3)
        XCTAssertEqual(changes.map(\.at), changes.map(\.at).sorted())
        XCTAssertEqual(changes.first?.hasPower, false)
        if let firstChange = changes.first {
            XCTAssertEqual(firstChange.at.timeIntervalSince(day), 3_600, accuracy: 1)
        } else {
            XCTFail("Очікувану зміну не знайдено")
        }
    }

    func testCompactFormatBuildsContinuousPowerTimeline() {
        let queue = CompactQueue(
            id: "q1",
            n: "1.1",
            c: 1,
            d: ["0": [
                CompactInterval(s: 120, e: 240, t: "D"),
                CompactInterval(s: 600, e: 720, t: "D")
            ]]
        )

        let segments = ScheduleEngine.segments(from: [queue], queueNumber: "1.1", day: 0)

        XCTAssertEqual(segments.map(\.start), [0, 120, 240, 600, 720])
        XCTAssertEqual(segments.map(\.hasPower), [true, false, true, false, true])
        XCTAssertEqual(segments.reduce(0) { $0 + $1.duration }, 1_440)
    }

    func testEmergencyReportUsesRegionCatalog() {
        let snapshot = EmergencySnapshot(
            generatedAt: "2026-10-19",
            regions: [
                EmergencyArea(name: "Київ", slug: "kyiv", katottg: "UA80000000000093317"),
                EmergencyArea(name: "Харків", slug: "kharkiv", katottg: "UA63000000000010294")
            ],
            emergencies: [
                Emergency(katottg: "UA80000000000093317", level: 3, type: nil, start: "2026-10-18", end: nil),
                Emergency(katottg: "UA80000000000093317", level: 2, type: nil, start: "2026-10-19", end: nil)
            ]
        )

        let report = ScheduleEngine.emergencyReport(from: snapshot)

        XCTAssertEqual(report.activeCount, 1)
        XCTAssertEqual(report.areas.first?.name, "Київ")
        XCTAssertEqual(report.areas.first?.level, 3)
    }

    private func slot(_ from: String, _ to: String, power: Bool) -> ScheduleSlot {
        ScheduleSlot(
            time: "\(from) – \(to)",
            power: power,
            from: from,
            to: to,
            current: nil,
            supplier: nil
        )
    }
}
