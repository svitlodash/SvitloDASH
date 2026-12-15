import SwiftUI
import UIKit

struct RootView: View {
    @Environment(BootCoordinator.self) private var boot
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var selection = 0

    var body: some View {
        Group {
            if boot.isReady {
                MainTabView(selection: $selection)
                    .transition(.opacity)
            } else {
                BootView()
                    .transition(.opacity)
            }
        }
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.22), value: boot.isReady)
        .task {
            await boot.boot()
        }
        .onReceive(NotificationCenter.default.publisher(for: .svitloShutdown)) { _ in
            boot.shutdown()
        }
        .onReceive(
            NotificationCenter.default.publisher(
                for: UIApplication.didReceiveMemoryWarningNotification
            )
        ) { _ in
            boot.handleMemoryWarning()
        }
    }
}

struct MainTabView: View {
    @Binding var selection: Int

    var body: some View {
        TabView(selection: $selection) {
            NavigationStack {
                HomeView(tabSelection: $selection)
            }
            .tabItem {
                Label("Головна", systemImage: "house.fill")
            }
            .tag(0)

            NavigationStack {
                ScheduleView()
            }
            .tabItem {
                Label("Графік", systemImage: "calendar")
            }
            .tag(1)

            NavigationStack {
                DataView()
            }
            .tabItem {
                Label("Дані", systemImage: "externaldrive")
            }
            .tag(2)

            NavigationStack {
                DiagnosticsView()
            }
            .tabItem {
                Label("Діагностика", systemImage: "heart.text.square")
            }
            .tag(3)
        }
    }
}

struct BootView: View {
    @Environment(BootCoordinator.self) private var boot
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(spacing: 28) {
            Spacer()

            VStack(spacing: 10) {
                Image(systemName: "bolt.fill")
                    .font(.system(size: 54))
                    .foregroundStyle(.tint)
                    .accessibilityHidden(true)
                    .symbolEffect(.pulse, isActive: !boot.isReady && boot.bootError == nil)

                Text("СвітлоДаш")
                    .font(.largeTitle.bold())

                Text("Усе працює на вашому iPhone")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }

            VStack(alignment: .leading, spacing: 12) {
                ForEach(BootCoordinator.Step.allCases) { step in
                    let done = boot.completedSteps.contains(step)
                    HStack(spacing: 12) {
                        Image(systemName: done ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(done ? Color.green : Color.secondary)
                            .imageScale(.large)
                            .accessibilityHidden(true)
                        Text(step.title)
                            .font(.body)
                        Spacer(minLength: 8)
                    }
                    .frame(minHeight: 44)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(step.title)
                    .accessibilityValue(done ? "Завершено" : "Очікує")
                    .animation(reduceMotion ? nil : .snappy, value: done)
                }
            }
            .frame(maxWidth: 420, alignment: .leading)
            .padding()
            .background(.regularMaterial, in: .rect(cornerRadius: 20))

            if let error = boot.bootError {
                VStack(spacing: 12) {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.body)
                        .foregroundStyle(.red)
                    Button("Спробувати ще раз") {
                        boot.retry()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                }
                .padding()
            }

            Spacer()
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(.systemGroupedBackground))
    }
}
