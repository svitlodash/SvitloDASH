import SwiftUI
import UIKit

extension Notification.Name {
    static let svitloShutdown = Notification.Name("com.svitlodash.shutdown")
}

@main
struct SvitloDashApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var boot = BootCoordinator()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(boot)
        }
        .onChange(of: scenePhase) { _, phase in
            boot.handleScenePhase(phase)
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    func applicationWillTerminate(_ application: UIApplication) {
        NotificationCenter.default.post(name: .svitloShutdown, object: nil)
    }
}
