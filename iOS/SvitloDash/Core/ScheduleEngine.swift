import Foundation

/// Чиста логіка графіка — без стану, без мережі, без залежності від UI.
enum ScheduleEngine {
    /// Графіки публікуються за київським часом; це час і відображаємо.
    static var timeZone: TimeZone {
        TimeZone(identifier: "Europe/Kyiv")
            ?? TimeZone(identifier: "Europe/Kiev")
            ?? .current
    }

    private static var calendar: Calendar {
        var calendar = Calendar.current
        calendar.timeZone = timeZone
        return calendar
    }

    // MARK: - Timeline

    struct Segment: Sendable, Equatable {
        let start: Int
        let end: Int
        let hasPower: Bool
        let rawTime: String?

        var duration: Int { max(0, end - start) }
    }

    private struct RawInterval {
        let start: Int
        let end: Int
        let power: Bool
        let raw: String?
    }

    /// Приводить слоти до неперервного добового проміжку 00:00–24:00.
    /// Коректні знімки містять інтервали на всю добу; пропуски (некоректні
    /// дані) продовжують попередній стан, щоб проміжок завжди був повним.
    static func segments(from slots: [ScheduleSlot]) -> [Segment] {
        let sorted: [RawInterval] = slots.compactMap { slot in
            let start = clamp(slot.startMinutes)
            let end = clamp(slot.endMinutes)
            guard end > start else { return nil }
            return RawInterval(start: start, end: end, power: slot.power, raw: slot.time)
        }
        .sorted { left, right in
            left.start < right.start || (left.start == right.start && left.end < right.end)
        }

        var result: [Segment] = []
        var cursor = 0
        var previousPower = true

        for item in sorted {
            if item.start > cursor {
                result.append(Segment(start: cursor, end: item.start, hasPower: previousPower, rawTime: nil))
            }
            let start = max(cursor, item.start)
            if item.end > start {
                result.append(Segment(start: start, end: min(1_440, item.end), hasPower: item.power, rawTime: item.raw))
                cursor = min(1_440, item.end)
                previousPower = item.power
            }
        }
        if cursor < 1_440 {
            result.append(Segment(start: cursor, end: 1_440, hasPower: previousPower, rawTime: nil))
        }
        return Self.merge(result)
    }

    /// Компактний формат містить лише інтервали відключень (`s`, `e` у хвилинах).
    static func segments(from compact: [CompactQueue], queueNumber: String, day: Int = 0) -> [Segment] {
        guard let selected = compact.first(where: { $0.n == queueNumber }),
              let intervals = selected.d[String(day)], !intervals.isEmpty
        else { return [] }

        let outages = intervals
            .map { (start: clamp($0.s), end: clamp($0.e)) }
            .filter { $0.end > $0.start }
            .sorted { $0.start < $1.start }

        var result: [Segment] = []
        var cursor = 0
        for interval in outages {
            if interval.start > cursor {
                result.append(Segment(start: cursor, end: interval.start, hasPower: true, rawTime: nil))
            }
            result.append(Segment(start: interval.start, end: interval.end, hasPower: false, rawTime: nil))
            cursor = interval.end
        }
        if cursor < 1_440 {
            result.append(Segment(start: cursor, end: 1_440, hasPower: true, rawTime: nil))
        }
        return Self.merge(result)
    }

    /// Об'єднує сусідні інтервали з однаковим станом: помилкових «змін»
    /// на межі двох сусідніх світлих або темних проміжків бути не повинно.
    private static func merge(_ segments: [Segment]) -> [Segment] {
        var merged: [Segment] = []
        for segment in segments {
            if let last = merged.last,
               last.end == segment.start,
               last.hasPower == segment.hasPower {
                merged[merged.count - 1] = Segment(
                    start: last.start,
                    end: segment.end,
                    hasPower: last.hasPower,
                    rawTime: last.rawTime ?? segment.rawTime
                )
            } else {
                merged.append(segment)
            }
        }
        return merged
    }

    private static func clamp(_ minutes: Int) -> Int {
        min(1_440, max(0, minutes))
    }

    // MARK: - Reference date

    /// Якщо знімок за сьогодні — працюємо з поточним часом.
    /// Для архівного знімка беремо поточний час доби, але дату знімка,
    /// і чесно позначаємо це як історичний перегляд.
    static func reference(
        for snapshotDate: String?,
        now: Date = Date(),
        calendar: Calendar = ScheduleEngine.calendar
    ) -> (date: Date, isHistorical: Bool) {
        guard let snapshotDate, let day = date(from: snapshotDate) else {
            return (now, false)
        }
        if calendar.isDate(day, inSameDayAs: now) {
            return (now, false)
        }
        let components = calendar.dateComponents([.hour, .minute, .second], from: now)
        let replay = calendar.date(
            bySettingHour: components.hour ?? 0,
            minute: components.minute ?? 0,
            second: components.second ?? 0,
            of: day
        ) ?? day
        return (replay, true)
    }

    static func date(from text: String?) -> Date? {
        guard let text else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.date(from: text)
    }

    static func dayStart(for date: Date) -> Date {
        let components = calendar.dateComponents([.year, .month, .day], from: date)
        return calendar.date(from: components) ?? date
    }

    static func minuteOfDay(_ date: Date) -> Int {
        let components = calendar.dateComponents([.hour, .minute], from: date)
        return (components.hour ?? 0) * 60 + (components.minute ?? 0)
    }

    static func timeString(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.timeZone = timeZone
        formatter.locale = Locale.current
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }

    static func durationString(seconds: TimeInterval?) -> String {
        guard let seconds, seconds > 0 else { return "—" }
        let totalMinutes = Int(seconds / 60)
        let hours = totalMinutes / 60
        let minutes = totalMinutes % 60
        if hours == 0 { return "\(minutes) хв" }
        if minutes == 0 { return "\(hours) год" }
        return "\(hours) год \(minutes) хв"
    }

    // MARK: - Status and transitions

    static func status(
        for segments: [Segment],
        at reference: Date,
        now: Date = Date(),
        isHistorical: Bool = false
    ) -> QueueStatus {
        let minute = minuteOfDay(reference)
        let current = segments.first { $0.start <= minute && minute < $0.end }
        let hasPower = current?.hasPower ?? true
        let start = dayStart(for: reference)

        var nextBoundary: Int?
        for segment in segments where segment.end > minute {
            nextBoundary = min(nextBoundary ?? 1_441, segment.end)
        }
        if nextBoundary == nil, let firstStart = segments.first?.start {
            nextBoundary = firstStart == 0 ? nil : 1_440 + firstStart
        }
        let changeAt = nextBoundary.map { start.addingTimeInterval(Double($0) * 60) }

        return QueueStatus(
            hasPower: hasPower,
            changeAt: changeAt,
            secondsToChange: changeAt.map { $0.timeIntervalSince(now) },
            slotStart: current.map { start.addingTimeInterval(Double($0.start) * 60) },
            slotEnd: current.map { start.addingTimeInterval(Double($0.end) * 60) },
            isHistorical: isHistorical,
            slotMinutes: current?.duration ?? 0,
            elapsedMinutes: current.map { max(0, minute - $0.start) } ?? 0
        )
    }

    static func changes(for segments: [Segment], after reference: Date, limit: Int = 4) -> [QueueChange] {
        guard !segments.isEmpty else { return [] }
        let starts = Set(segments.map(\.start)).sorted()
        // Один сегмент на весь день означає відсутність змін протягом доби.
        if starts == [0] { return [] }

        let start = dayStart(for: reference)
        var result: [QueueChange] = []
        for dayOffset in 0..<3 {
            let base = start.addingTimeInterval(Double(dayOffset) * 86_400)
            for minute in starts {
                let date = base.addingTimeInterval(Double(minute) * 60)
                guard date > reference else { continue }
                let segment = segments.first { $0.start == minute }
                result.append(
                    QueueChange(
                        id: "\(dayOffset)-\(minute)",
                        at: date,
                        hasPower: segment?.hasPower ?? true
                    )
                )
                if result.count >= limit { return result }
            }
        }
        return result
    }

    static func resolvedSlots(for segments: [Segment], on date: Date) -> [ResolvedSlot] {
        let start = dayStart(for: date)
        return segments.map { segment in
            ResolvedSlot(
                id: "\(segment.start)",
                start: start.addingTimeInterval(Double(segment.start) * 60),
                end: start.addingTimeInterval(Double(segment.end) * 60),
                hasPower: segment.hasPower,
                raw: segment.rawTime
            )
        }
    }

    // MARK: - Emergencies

    static func emergencyReport(from snapshot: EmergencySnapshot?) -> EmergencyReport {
        guard let snapshot else {
            return EmergencyReport(generatedAt: nil, activeCount: 0, areas: [])
        }
        let names = Dictionary(
            snapshot.regions.compactMap { area -> (String, String)? in
                guard let katottg = area.katottg else { return nil }
                return (katottg, area.name)
            },
            uniquingKeysWith: { first, _ in first }
        )

        let grouped = Dictionary(grouping: snapshot.emergencies) { $0.katottg }
        let areas = grouped.compactMap { katottg, items -> EmergencyReport.EmergencyAreaReport? in
            guard let name = names[katottg], let level = items.map(\.level).compactMap({ $0 }).max()
            else { return nil }
            let area = snapshot.regions.first { $0.katottg == katottg }
            return EmergencyReport.EmergencyAreaReport(
                slug: area?.slug ?? katottg,
                name: name,
                level: level,
                since: items.compactMap(\.start).min()
            )
        }
        .sorted { $0.level > $1.level || ($0.level == $1.level && $0.name < $1.name) }

        return EmergencyReport(
            generatedAt: snapshot.generatedAt,
            activeCount: areas.count,
            areas: areas
        )
    }
}
