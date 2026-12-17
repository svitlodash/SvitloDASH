#if AGENT_MODE
import AppKit
import Carbon

/// Точка входу фонового віджета меню-бара (окремий процес).
/// Той самий код, що й головний застосунок, але без вікна: агент живе
/// після закриття застосунку та показує статус світла в меню-барі.
@main
struct WidgetAgentMain {
    static func main() {
        // Перетворюємо процес на UI-element ДО створення NSApplication:
        // інакше LaunchServices реєструє агента як окремий Foreground-
        // застосунок і Dock показує другу плитку того самого бандла.
        var psn = ProcessSerialNumber(highLongOfPSN: 0, lowLongOfPSN: UInt32(kCurrentProcess))
        _ = TransformProcessType(&psn, ProcessApplicationTransformState(kProcessTransformToUIElementApplication))
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
#endif
