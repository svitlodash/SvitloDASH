import Foundation
import Darwin

/// Реальні показники процесу — без оцінок і вигаданих значень.
/// `os_proc_available_memory` існує лише на iOS, тому на macOS значення
/// доступної пам'яті чесно повертається як `nil`.
enum SystemMetrics {
    static func sample() -> ResourceSnapshot {
        var info = mach_task_basic_info()
        var count = mach_msg_type_number_t(
            MemoryLayout<mach_task_basic_info>.size / MemoryLayout<integer_t>.size
        )

        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { raw in
                task_info(
                    mach_task_self_,
                    task_flavor_t(MACH_TASK_BASIC_INFO),
                    raw,
                    &count
                )
            }
        }

        let resident: UInt64 = result == KERN_SUCCESS ? UInt64(info.resident_size) : 0
        let cpu = result == KERN_SUCCESS
            ? Double(info.user_time.seconds + info.system_time.seconds)
                + Double(info.user_time.microseconds + info.system_time.microseconds) / 1_000_000
            : 0

        #if os(iOS)
        let available: UInt64? = UInt64(os_proc_available_memory())
        #else
        let available: UInt64? = nil
        #endif

        return ResourceSnapshot(
            residentBytes: resident,
            availableBytes: available,
            cpuSeconds: cpu,
            cpuFraction: nil,
            uptime: ProcessInfo.processInfo.systemUptime,
            sampledAt: Date()
        )
    }

    /// Частка одного ядра, використана процесом за інтервал між двома пробами.
    static func cpuFraction(from previous: ResourceSnapshot, to current: ResourceSnapshot) -> Double? {
        let cpuDelta = current.cpuSeconds - previous.cpuSeconds
        let wallDelta = current.uptime - previous.uptime
        guard wallDelta > 0, cpuDelta >= 0 else { return nil }
        let cores = max(1, ProcessInfo.processInfo.processorCount)
        return min(1, max(0, cpuDelta / wallDelta / Double(cores)))
    }
}
