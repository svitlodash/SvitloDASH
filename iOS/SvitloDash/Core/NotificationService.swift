import Foundation
import UserNotifications

/// Локальні сповіщення. Працюють без пуш-серверів і без інтернету.
/// Дозвіл запитуємо лише тоді, коли користувач увімкнув цю функцію.
@MainActor
final class NotificationService {
    private static let identifierPrefix = "svitlodash.queue."
    private let center = UNUserNotificationCenter.current()

    private(set) var isAuthorized = false

    func refreshAuthorization() async {
        let settings = await center.notificationSettings()
        isAuthorized = settings.authorizationStatus == .authorized
    }

    @discardableResult
    func requestAuthorization() async -> Bool {
        let granted = (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
        isAuthorized = granted
        return granted
    }

    func schedule(region: String, queue: String, changes: [QueueChange]) async {
        guard isAuthorized else { return }
        cancelScheduled()

        let now = Date()
        var scheduledIdentifiers: [String] = []
        for change in changes.prefix(3) {
            let interval = change.at.timeIntervalSince(now)
            guard interval > 60, interval < 86_400 else { continue }

            let content = UNMutableNotificationContent()
            content.title = change.hasPower ? "Світло повернулося" : "Скоро відключать"
            content.body = "\(region), черга \(queue) — \(ScheduleEngine.timeString(change.at)) за київським часом."
            content.sound = .default
            content.categoryIdentifier = "svitlodash.queue"

            let trigger = UNTimeIntervalNotificationTrigger(
                timeInterval: interval,
                repeats: false
            )
            let identifier = Self.identifierPrefix + change.id
            let request = UNNotificationRequest(
                identifier: identifier,
                content: content,
                trigger: trigger
            )
            try? await center.add(request)
            scheduledIdentifiers.append(identifier)
        }
        UserDefaults.standard.set(scheduledIdentifiers, forKey: "svitlodash.scheduledNotifications")
    }

    func cancelScheduled() {
        let identifiers = UserDefaults.standard.array(forKey: "svitlodash.scheduledNotifications") as? [String] ?? []
        center.removePendingNotificationRequests(withIdentifiers: identifiers)
        UserDefaults.standard.removeObject(forKey: "svitlodash.scheduledNotifications")
    }
}
