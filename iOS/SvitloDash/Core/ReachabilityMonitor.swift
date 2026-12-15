import Foundation
import Network
import Observation

/// Інформаційний монітор стану мережі. Додаток працює однаково без неї;
/// цей клас лише чесно показує, чи є зовнішня мережа в діагностиці.
@MainActor
@Observable
final class ReachabilityMonitor {
    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "com.svitlodash.reachability", qos: .utility)

    private(set) var statusText = "Перевіряється…"
    private(set) var hasConnection = false

    func start() {
        monitor.pathUpdateHandler = { [weak self] path in
            Task { @MainActor [weak self] in
                guard let self else { return }
                self.hasConnection = path.status == .satisfied
                if path.status != .satisfied {
                    self.statusText = "Немає зовнішньої мережі — працюємо локально"
                } else if path.usesInterfaceType(.wifi) {
                    self.statusText = "Wi-Fi (не використовується)"
                } else if path.usesInterfaceType(.cellular) {
                    self.statusText = "Стовпчик (не використовується)"
                } else {
                    self.statusText = "Мережа доступна (не використовується)"
                }
            }
        }
        monitor.start(queue: queue)
    }

    func stop() { monitor.cancel() }
}
