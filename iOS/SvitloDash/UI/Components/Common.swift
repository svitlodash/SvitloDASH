import SwiftUI

struct StatusBadge: View {
    let status: HealthStatus
    var compact = false

    var body: some View {
        Label {
            if !compact {
                Text(status.label)
            }
        } icon: {
            Image(systemName: status.symbolName)
                .imageScale(.small)
        }
        .font(.caption.weight(.semibold))
        .foregroundStyle(foreground)
        .padding(.horizontal, compact ? 8 : 10)
        .padding(.vertical, 6)
        .background(background, in: .capsule)
        .accessibilityLabel(status.label)
    }

    private var foreground: Color {
        switch status {
        case .ok: .green
        case .warning: .orange
        case .critical: .red
        }
    }

    private var background: Color {
        switch status {
        case .ok: .green.opacity(0.14)
        case .warning: .orange.opacity(0.14)
        case .critical: .red.opacity(0.14)
        }
    }
}

struct MetricTile: View {
    let title: String
    let value: String
    let symbolName: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label(title, systemImage: symbolName)
                .font(.caption)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text(value)
                .font(.headline)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
                .accessibilityLabel("\(title): \(value)")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.regularMaterial, in: .rect(cornerRadius: 14))
        .frame(minHeight: 88)
    }
}

/// Добова шкала графіка. Колір дублюється підписами та символами поруч,
/// тому стан не передається лише кольором.
struct TimelineBar: View {
    let segments: [ScheduleEngine.Segment]
    var showsMarker = false

    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 1.5) {
                ForEach(segments, id: \.start) { segment in
                    Rectangle()
                        .fill(segment.hasPower ? Color.green.opacity(0.7) : Color.orange.opacity(0.85))
                        .frame(
                            width: max(
                                1,
                                geometry.size.width * CGFloat(segment.duration) / 1_440
                            )
                        )
                }
            }
            .overlay(alignment: .leading) {
                if showsMarker {
                    Rectangle()
                        .fill(Color.primary.opacity(0.55))
                        .frame(width: 2)
                        .offset(x: geometry.size.width * markerFraction)
                }
            }
        }
        .frame(height: 26)
        .clipShape(.rect(cornerRadius: 8))
        .accessibilityHidden(true)
    }

    private var markerFraction: CGFloat {
        let minute = ScheduleEngine.minuteOfDay(Date())
        return CGFloat(minute) / 1_440
    }
}

struct LegendRow: View {
    var body: some View {
        HStack(spacing: 16) {
            Label("Світло є", systemImage: "bolt.fill")
                .foregroundStyle(.green)
            Label("Відключення", systemImage: "bolt.slash.fill")
                .foregroundStyle(.orange)
        }
        .font(.caption)
        .accessibilityElement(children: .combine)
    }
}

struct InformativeEmptyState: View {
    let symbolName: String
    let title: String
    let message: String

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: symbolName)
        } description: {
            Text(message)
        }
        .frame(minHeight: 260)
    }
}
