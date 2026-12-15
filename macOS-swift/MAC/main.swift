import SwiftUI
import WebKit
import UserNotifications
import AppKit
import QuartzCore
import Darwin

// MARK: - Лог додатка
enum AppLog {
    /// Лог у ~/Library/Application Support/BezSvitla/app.log
    static var url: URL {
        ViewModel.dataDirectory.appendingPathComponent("app.log")
    }

    static func write(_ message: String) {
        let line = "[\(Date())] \(message)\n"
        print(line, terminator: "")
        guard let data = line.data(using: .utf8) else { return }
        let fm = FileManager.default
        if fm.fileExists(atPath: url.path),
           let handle = try? FileHandle(forWritingTo: url) {
            handle.seekToEndOfFile()
            handle.write(data)
            try? handle.close()
        } else {
            try? fm.createDirectory(at: url.deletingLastPathComponent(),
                                    withIntermediateDirectories: true)
            try? data.write(to: url)
        }
    }
}

/// Шлях виконуваного файлу процесу за pid (через libproc).
func executablePath(ofPid pid: Int) -> String? {
    guard pid > 0 else { return nil }
    var buffer = [CChar](repeating: 0, count: 4096)
    let len = proc_pidpath(pid_t(pid), &buffer, UInt32(buffer.count))
    guard len > 0 else { return nil }
    return String(cString: buffer)
}

/// Чи живий саме НАШ процес із цим pid?
/// kill(pid, 0) недостатньо: після перезавантаження pid переиспользується
/// системними процесами (був випадок: bz.mainPid=735 дістався imagent —
/// застосунок назавжди «знаходив» живу копію і виходив на старті).
func svitloPidAlive(_ pid: Int) -> Bool {
    guard pid > 0, kill(pid_t(pid), 0) == 0,
          let path = executablePath(ofPid: pid) else { return false }
    return path.contains("SvitloDash.app") || path.contains("Svitlo 2.3.app") || path.contains("SvitloAgent")
}

// MARK: - Спільний стан
//
// Стан, який бачать і вікно, і трей, і фоновий спостерігач. Тримаємо
// його в одному місці, щоб «моя черга» та перемикач сповіщень жили
// і після закриття вікна (додаток працює у треї).
final class AppState {
    static let shared = AppState()

    private enum Keys {
        static let notifications = "bz.notifications"
        static let myRegion = "bz.myRegion"
        static let myQueue = "bz.myQueue"
    }

    /// Порт локального сервера.
    var port: Int = 5678
    /// Модель вікна — живе в AppState, щоб трей міг відкрити вікно
    /// навіть тоді, коли сцена ще не створила вікно.
    lazy var vm = ViewModel(port: 5678)
    /// Відкрити головне вікно (SwiftUI openWindow).
    var openMainWindow: (() -> Void)?
    /// Зупинити локальний сервер (викликається при виході з додатка).
    var stopServer: (() -> Void)?
    /// Чи сервер відповідає.
    var isServerRunning = false
    /// macOS дозволив сповіщення для цього додатка?
    var notificationsAllowed = false
    /// Статус дозволу в macOS (щоб знати: спитати ще раз чи відкрити налаштування).
    var notificationStatus: UNAuthorizationStatus = .notDetermined

    /// Сповіщення увімкнені? Зберігається між запусками.
    var notificationsEnabled: Bool {
        get { UserDefaults.standard.object(forKey: Keys.notifications) as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: Keys.notifications) }
    }

    /// «Моя черга» — дублюємо localStorage дашборду, щоб нативний
    /// спостерігач рахував стан світла, коли вікно закрите.
    var myRegion: String? {
        get { UserDefaults.standard.string(forKey: Keys.myRegion) }
        set { UserDefaults.standard.set(newValue, forKey: Keys.myRegion) }
    }

    var myQueue: String? {
        get { UserDefaults.standard.string(forKey: Keys.myQueue) }
        set { UserDefaults.standard.set(newValue, forKey: Keys.myQueue) }
    }
}

// MARK: - Нативні сповіщення macOS

/// Ретро-звук: коротке 8-bit арпеджіо квадратною хвилею на події
/// нових/оновлених графіків та змін стану світла.
enum RetroSound {
    private static var currentSound: NSSound?
    private static var lastPlayed = Date.distantPast
    private static let lock = NSLock()

    static func play() {
        lock.lock(); defer { lock.unlock() }
        let now = Date()
        guard now.timeIntervalSince(lastPlayed) >= 1.5 else { return }
        lastPlayed = now
        guard let url = wavURL() else { return }
        let sound = NSSound(contentsOf: url, byReference: false)
        currentSound = sound
        if sound?.play() == true {
            AppLog.write("Ретро-звук відтворено")
        }
    }

    /// WAV на льоту: квадратне арпеджіо B5–E6–G6–C7 із загасанням (22050 Гц, моно).
    private static func wavURL() -> URL? {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("svitlo-retro.wav")
        if let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
           (attrs[.size] as? NSNumber).flatMap({ $0.intValue > 44 ? $0 : nil }) != nil {
            return url
        }
        let sampleRate = 22050
        let samplesPerNote = Int(Double(sampleRate) * 0.09)
        let notes = [987.77, 1318.51, 1567.98, 2093.0]
        var pcm = Data()
        pcm.reserveCapacity(notes.count * samplesPerNote * 2)
        for f in notes {
            for n in 0..<samplesPerNote {
                let t = Double(n) / Double(sampleRate)
                let sign: Double = (t * f).truncatingRemainder(dividingBy: 1) < 0.5 ? 1 : -1
                let env = exp(-3.0 * Double(n) / Double(samplesPerNote))
                let v = Int16(sign * env * 0.35 * 32767)
                pcm.append(contentsOf: withUnsafeBytes(of: v.littleEndian) { Array($0) })
            }
        }
        var d = Data()
        func tag(_ s: String) { d.append(contentsOf: Array(s.utf8)) }
        func u32(_ v: UInt32) { d.append(contentsOf: withUnsafeBytes(of: v.littleEndian) { Array($0) }) }
        func u16(_ v: UInt16) { d.append(contentsOf: withUnsafeBytes(of: v.littleEndian) { Array($0) }) }
        tag("RIFF"); u32(UInt32(36 + pcm.count)); tag("WAVE")
        tag("fmt "); u32(16); u16(1); u16(1); u32(UInt32(sampleRate)); u32(UInt32(sampleRate * 2)); u16(2); u16(16)
        tag("data"); u32(UInt32(pcm.count))
        d.append(pcm)
        return (try? d.write(to: url)) != nil ? url : nil
    }
}

enum Notifier {
    /// Показати сповіщення в центрі сповіщень macOS.
    static func send(title: String, body: String) {
        guard AppState.shared.notificationsEnabled else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        // Ретро-звук на подіях графіків і світла (службові перемикачі/помилки — без звуку).
        let silentTitles = ["🔔 Сповіщення увімкнено", "🔕 Сповіщення вимкнено", "⚠️ Не вдалося оновити дані"]
        if !silentTitles.contains(where: { title.hasPrefix($0) }) {
            RetroSound.play()
        }
        let request = UNNotificationRequest(identifier: UUID().uuidString,
                                            content: content,
                                            trigger: nil)
        UNUserNotificationCenter.current().add(request) { error in
            if let error {
                AppLog.write("Помилка надсилання сповіщення «\(title)»: \(error)")
            } else {
                AppLog.write("Сповіщення надіслано: \(title)")
            }
        }
    }

    /// Запросити дозвіл (система показує запит лише один раз).
    static func requestPermission() {
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            let status = settings.authorizationStatus
            AppState.shared.notificationStatus = status
            AppState.shared.notificationsAllowed =
                (status == .authorized || status == .provisional)
            AppLog.write("Сповіщення: \(status.rawValue) (дозволено: \(AppState.shared.notificationsAllowed))")
            switch status {
            case .notDetermined:
                // .provisional — macOS видає дозвіл одразу (без запиту), тож
                // сповіщення працюють навіть якщо користувач не встиг
                // натиснути «Дозволити». Банер з «Дозволити» macOS покаже сам.
                // Фоновий агент — accessory-процес: активуємось, щоб macOS
                // показала діалог дозволу саме цьому процесу.
                NSApp.activate(ignoringOtherApps: true)
                center.requestAuthorization(options: [.alert, .badge, .sound, .provisional]) { granted, error in
                    if let error { print("Помилка доступу до сповіщень: \(error)") }
                    if !granted { print("Сповіщення не дозволено користувачем") }
                    AppState.shared.notificationsAllowed = granted
                    AppLog.write("Сповіщення дозволено: \(granted)")
                }
            case .denied:
                print("Сповіщення заборонені у системних налаштуваннях")
            default:
                break
            }
        }
    }
}

// MARK: - ViewModel
final class ViewModel: ObservableObject {
    @Published var isServerRunning = false
    @Published var startupError: String?
    @Published var status = "Запуск сервера…"
    @Published var port: Int

    private var serverProcess: Process?
    /// Telegram-бот працює окремим процесом: long-polling не блокує сервер.
    private var botProcess: Process?
    private var timer: Timer?
    private var healthAttempts = 0
    private var adoptionTimer: Timer?
    private var adoptionAttempts = 0
    private var adoptionStartedAt: Date?
    private var watchTimer: Timer?
    private var watchFailures = 0
    private var dataDir: URL?

    /// Файли програми — копіюються при кожному запуску (щоб оновлення підхоплювались).
    private static let programFiles = [
        "serve.py", "bezsvitla_api.py", "emergency_api.py", "telegram_gpv.py",
        "telegram_bot.py",
        "dashboard.html",
        "sw.js", "manifest.webmanifest", "icon.svg", "requirements.txt",
    ]

    /// Python-пакет бекенду (FastAPI + SQLite + планувальник) і локальні шрифти.
    private static let programDirectories = ["app", "fonts", "static"]

    init(port: Int = 5678) {
        self.port = port
        // Сервер має жити, поки додаток у треї — глушимо його лише при виході.
        AppState.shared.stopServer = { [weak self] in self?.stopServer() }
    }

    /// Робоча тека з правом запису: ~/Library/Application Support/BezSvitla
    /// (бандл .app підписаний і доступний лише для читання).
    static var dataDirectory: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("BezSvitla", isDirectory: true)
    }

    /// Розкладає ресурси бандла у теку з правом запису. Повертає цю теку.
    private func prepareDataDirectory() throws -> URL {
        let fm = FileManager.default
        let dir = ViewModel.dataDirectory
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)

        func copy(_ name: String, overwrite: Bool) throws {
            let nsName = name as NSString
            guard let src = Bundle.main.path(forResource: nsName.deletingPathExtension,
                                            ofType: nsName.pathExtension) else { return }
            let dst = dir.appendingPathComponent(name)
            if overwrite || !fm.fileExists(atPath: dst.path) {
                if fm.fileExists(atPath: dst.path) { try fm.removeItem(at: dst) }
                try fm.copyItem(atPath: src, toPath: dst.path)
            }
        }

        // Живе оновлення з git уже застосувало файли в теці даних для цієї
        // версії бандла — не затираємо їх копією з бандла при старті сервера.
        let markerURL = dir.appendingPathComponent(".git-update-marker")
        let bundleVer = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
        var keepApplied = false
        if let marker = try? String(contentsOf: markerURL, encoding: .utf8) {
            keepApplied = marker.trimmingCharacters(in: .whitespacesAndNewlines).hasSuffix("|" + bundleVer)
        }

        for name in ViewModel.programFiles { try copy(name, overwrite: !keepApplied) }

        // Пакет app/ копіюється цілком, інакше FastAPI не знайде модулі.
        for name in ViewModel.programDirectories {
            if keepApplied { continue }
            guard let src = Bundle.main.resourceURL?.appendingPathComponent(name),
                  fm.fileExists(atPath: src.path) else { continue }
            let dst = dir.appendingPathComponent(name)
            if fm.fileExists(atPath: dst.path) { try fm.removeItem(at: dst) }
            try fm.copyItem(at: src, to: dst)
        }

        // Стартові знімки для першого запуску (SQLite заповниться з них).
        if let seedSrc = Bundle.main.resourceURL?.appendingPathComponent("data/seed"),
           fm.fileExists(atPath: seedSrc.path) {
            let seedDst = dir.appendingPathComponent("data/seed")
            if !fm.fileExists(atPath: seedDst.path) {
                try fm.createDirectory(at: seedDst.deletingLastPathComponent(),
                                       withIntermediateDirectories: true)
                try fm.copyItem(at: seedSrc, to: seedDst)
            }
        }

        // Прибираємо файли старої версії, які більше не використовуються.
        let legacyFiles = [
            "make_dashboard.py",
            "schedules.json", "schedules.tomorrow.json", "schedules.prev.json",
            "schedules.cek.json", "schedules.alerts.json", "schedules.alertsq.json",
            "schedules.alertsq.tomorrow.json", "schedules.yasno.json",
        ]
        for name in legacyFiles {
            let path = dir.appendingPathComponent(name)
            if fm.fileExists(atPath: path.path) { try? fm.removeItem(at: path) }
        }

        let serve = dir.appendingPathComponent("serve.py")
        let html = dir.appendingPathComponent("dashboard.html")
        guard fm.fileExists(atPath: serve.path), fm.fileExists(atPath: html.path) else {
            throw NSError(domain: "BezSvitla", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "У бандлі немає serve.py або dashboard.html",
            ])
        }
        return dir
    }

    /// Знаходить python3: спершу PATH, потім типові місця встановлення.
    private func pythonPath() -> String? {
        let fm = FileManager.default
        var candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        if let path = ProcessInfo.processInfo.environment["PATH"] {
            for dir in path.split(separator: ":") {
                candidates.append(String(dir) + "/python3")
            }
        }
        return candidates.first { fm.isExecutableFile(atPath: $0) }
    }

    /// Вільний локальний порт, починаючи з 5678. Якщо 5678 зайнятий
    /// (наприклад, сервером від старого екземпляра), беремо наступний.
    private func availablePort(startingAt start: Int) -> Int {
        for candidate in start..<(start + 30) where isPortFree(candidate) {
            return candidate
        }
        return start
    }

    private func isPortFree(_ port: Int) -> Bool {
        let sock = socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return false }
        defer { close(sock) }
        // Дозволяємо повторно зв'язати порт, якщо попередній сервер щойно
        // завершився (сокет лишається у TIME_WAIT ще хвилину).
        var reuse: Int32 = 1
        setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &reuse,
                   socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        // Перевіряємо саме 127.0.0.1: сервер слухає на ньому. Перевірка
        // через 0.0.0.0 з SO_REUSEADDR бреше, коли старий сервер ще живий.
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let result = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return result == 0
    }

    func startServer() {
        if let process = serverProcess, !process.isRunning {
            serverProcess = nil
            isServerRunning = false
            AppState.shared.isServerRunning = false
        }
        guard serverProcess == nil, adoptionTimer == nil, !isServerRunning else { return }
        startupError = nil
        // Фоновий віджет-агент міг уже підняти сервер — тоді приєднуємось
        // до нього замість запуску дублюючого процесу.
        adoptionAttempts = 0
        adoptionStartedAt = Date()
        adoptionTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.probeAdoption()
        }
        probeAdoption()
    }

    private var adoptionPort: Int {
        let saved = UserDefaults.standard.integer(forKey: "bz.serverPort")
        return saved > 0 ? saved : 5678
    }

    private func probeAdoption() {
        let targetPort = adoptionPort
        guard let url = URL(string: "http://127.0.0.1:\(targetPort)/api/health") else {
            finishAdoption(port: targetPort)
            return
        }
        URLSession.shared.dataTask(with: url) { [weak self] _, response, _ in
            let code = (response as? HTTPURLResponse)?.statusCode ?? 0
            DispatchQueue.main.async {
                guard let self else { return }
                if code == 200 {
                    self.finishAdoption(port: targetPort)
                } else {
                    self.adoptionAttempts += 1
                    if self.adoptionAttempts >= 15 {
                        self.adoptionTimer?.invalidate()
                        self.adoptionTimer = nil
                        self.adoptionAttempts = 0
#if AGENT_MODE
                        // Агент — єдиний власник сервера.
                        self.spawnOwnServer()
#else
                        // Головний застосунок сервер сам не піднімає: це робить
                        // фоновий агент. Продовжуємо приєднання; власний запуск —
                        // лише якщо агента немає або він довго не відповідає.
                        let agentPath = Bundle.main.bundlePath + "/Contents/MacOS/SvitloAgent"
                        let waitedLong = (self.adoptionStartedAt.map { Date().timeIntervalSince($0) } ?? 0) > 180
                        if FileManager.default.isExecutableFile(atPath: agentPath), !waitedLong {
                            self.adoptionTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
                                self?.probeAdoption()
                            }
                        } else {
                            self.spawnOwnServer()
                        }
#endif
                    }
                }
            }
        }.resume()
    }

    private func finishAdoption(port: Int) {
        adoptionTimer?.invalidate()
        adoptionTimer = nil
        self.port = port
        AppState.shared.port = port
        UserDefaults.standard.set(port, forKey: "bz.serverPort")
        dataDir = ViewModel.dataDirectory
        isServerRunning = true
        AppState.shared.isServerRunning = true
        status = "Готово"
        AppLog.write("Приєднався до наявного сервера (порт \(port))")
        startWatchdog()
        startBot()
    }

    /// Стежить за здоров'ям сервера й самостійно піднімає його після збою,
    /// щоб віджет ніколи не лишався без даних.
    private func startWatchdog() {
        watchTimer?.invalidate()
        watchTimer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in
            self?.watchdogTick()
        }
    }

    private func watchdogTick() {
        if let process = serverProcess, !process.isRunning {
            serverProcess = nil
            isServerRunning = false
            AppState.shared.isServerRunning = false
        }
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { return }
        URLSession.shared.dataTask(with: url) { [weak self] _, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async {
                guard let self else { return }
                if ok {
                    self.watchFailures = 0
                    if !self.isServerRunning {
                        self.isServerRunning = true
                        AppState.shared.isServerRunning = true
                        AppLog.write("Сервер знову доступний (порт \(self.port))")
                    }
                } else {
                    self.isServerRunning = false
                    AppState.shared.isServerRunning = false
                    self.watchFailures += 1
                    if self.watchFailures >= 2, let process = self.serverProcess, process.isRunning {
                        // Процес завис і не відповідає — вбиваємо, щоб підняти свіжий.
                        AppLog.write("Сервер не відповідає — перезапускаю")
                        kill(process.processIdentifier, SIGKILL)
                        self.serverProcess = nil
                        self.watchFailures = 0
                    }
                    self.startServer()
                }
            }
        }.resume()
    }

    private func spawnOwnServer() {
        // Якщо інший процес (агент або застосунок) уже піднімає сервер —
        // не дублюємо: повертаємось до спроб приєднання.
        let defaults = UserDefaults.standard
        let now = Date().timeIntervalSince1970
        let stampAt = defaults.double(forKey: "bz.serverSpawningAt")
        let stampPid = defaults.integer(forKey: "bz.serverSpawningPid")
        if stampPid > 0, stampPid != Int(ProcessInfo.processInfo.processIdentifier),
           now - stampAt < 30, svitloPidAlive(stampPid) {
            adoptionAttempts = 0
            adoptionTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
                self?.probeAdoption()
            }
            return
        }
        defaults.set(now, forKey: "bz.serverSpawningAt")
        defaults.set(Int(ProcessInfo.processInfo.processIdentifier), forKey: "bz.serverSpawningPid")

        // Якщо 5678 зайнятий старим сервером — не падаємо, а беремо інший порт.
        let chosenPort = availablePort(startingAt: port)
        if chosenPort != port {
            AppLog.write("Порт \(port) зайнятий — використовую \(chosenPort)")
        }
        port = chosenPort
        AppState.shared.port = chosenPort
        UserDefaults.standard.set(chosenPort, forKey: "bz.serverPort")
        AppLog.write("Запускаю сервер на порту \(port)…")

        let dir: URL
        do {
            dir = try prepareDataDirectory()
        } catch {
            startupError = "Не вдалося підготувати дані: \(error.localizedDescription)"
            return
        }
        dataDir = dir

        guard let python = pythonPath() else {
            startupError = """
            Не знайдено python3.

            Встановіть Python 3 або Command Line Tools:
            xcode-select --install
            """
            return
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [dir.appendingPathComponent("serve.py").path, String(port)]
        process.currentDirectoryURL = dir
        // Сервер пише у server.log — так видно, чому він впав.
        let logURL = dir.appendingPathComponent("server.log")
        try? "".write(to: logURL, atomically: true, encoding: .utf8)
        if let handle = FileHandle(forWritingAtPath: logURL.path) {
            process.standardOutput = handle
            process.standardError = handle
        } else {
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
        }
        // Якщо додаток вб'ють — сервер теж має померти, інакше порт
        // лишиться зайнятим і наступний запуск не працюватиме.
        var env = ProcessInfo.processInfo.environment
        env["SVITLO_WATCH_PARENT"] = "1"
        env["HOST"] = "127.0.0.1"
        env["SVITLO_VERSION"] = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "1.0.13"
        process.environment = env
        do {
            try process.run()
        } catch {
            startupError = "Не вдалося запустити сервер: \(error.localizedDescription)"
            return
        }
        AppLog.write("Сервер запущено (pid \(process.processIdentifier), порт \(port))")
        serverProcess = process
        status = "Запуск сервера…"
        healthAttempts = 0

        // Перший запуск може створювати .venv і ставити FastAPI —
        // тому чекаємо на /api/health, а не просто на запуск процесу.
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.checkHealth()
        }
        checkHealth()
    }

    private func checkHealth() {
        guard let process = serverProcess else { return }
        if !process.isRunning {
            timer?.invalidate()
            timer = nil
            serverProcess = nil
            AppState.shared.isServerRunning = false

            // Порт міг перехопити сервер від попереднього запуску.
            // Не показуємо помилку — тихо беремо наступний вільний порт.
            if let dataDir,
               let log = try? String(contentsOf: dataDir.appendingPathComponent("server.log"),
                                     encoding: .utf8),
               log.contains("address already in use"),
               port < 5707 {
                let next = port + 1
                AppLog.write("Порт \(port) зайнятий — повторюю на \(next)")
                port = next
                AppState.shared.port = next
                startServer()
                return
            }

            AppLog.write("Сервер завершився (див. server.log)")
            startupError = "Сервер завершився. Перевірте server.log у теці даних."
            return
        }

        healthAttempts += 1
        if healthAttempts > 180 {
            timer?.invalidate()
            timer = nil
            startupError = "Сервер не відповідає. Перевірте, чи встановлено Python 3.10+."
            return
        }

        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { return }
        URLSession.shared.dataTask(with: url) { [weak self] _, response, _ in
            guard let self else { return }
            let code = (response as? HTTPURLResponse)?.statusCode ?? 0
            guard process.isRunning else { return }
            if code == 200 {
                DispatchQueue.main.async {
                    // Не показуємо дашборд, якщо саме наш сервер уже впав
                    // (наприклад, порт перехопив старий екземпляр).
                    guard process.isRunning else { return }
                    self.timer?.invalidate()
                    self.timer = nil
                    self.isServerRunning = true
                    AppState.shared.isServerRunning = true
                    self.status = "Готово"
                    AppLog.write("Сервер готовий")
                    self.startWatchdog()
                    self.startBot()
                }
            }
        }.resume()
    }

    // MARK: Telegram-бот

    /// Бот стартує навіть без токена: він сам стежить за telegram_config.json
    /// і підхоплює токен, коли користувач його додає (без перезапуску додатка).
    private func startBot() {
        guard botProcess == nil, let dir = dataDir, let python = pythonPath() else { return }
        // Бот спільний для застосунку й віджет-агента: не запускаємо дублікат.
        if let pid = UserDefaults.standard.object(forKey: "bz.botPid") as? Int,
           pid > 0, kill(pid_t(pid), 0) == 0,
           let exe = executablePath(ofPid: pid),
           exe.contains("BezSvitla") || exe.contains("SvitloDash.app") || exe.contains("Svitlo 2.3.app") {
            AppLog.write("Telegram-бот уже працює (pid \(pid)) — не дублюю")
            return
        }
        let script = dir.appendingPathComponent("telegram_bot.py").path
        guard FileManager.default.fileExists(atPath: script) else {
            AppLog.write("telegram_bot.py не знайдено в теці даних — бота не запущено")
            return
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        // Спільна тека з сервером (services.notify_telegram пише саме сюди).
        let botDir = dir.appendingPathComponent("data", isDirectory: true)
        process.arguments = [script, "--data-dir", botDir.path,
                             "--api-url", "http://127.0.0.1:\(port)"]
        process.currentDirectoryURL = dir
        let logURL = dir.appendingPathComponent("telegram_bot_launch.log")
        if let handle = FileHandle(forWritingAtPath: logURL.path) {
            process.standardOutput = handle
            process.standardError = handle
        } else {
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
        }
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        process.environment = env
        do {
            try process.run()
            botProcess = process
            UserDefaults.standard.set(Int(process.processIdentifier), forKey: "bz.botPid")
            AppLog.write("Telegram-бот запущено (pid \(process.processIdentifier))")
        } catch {
            AppLog.write("Не вдалося запустити Telegram-бота: \(error.localizedDescription)")
        }
    }

    private func stopBot() {
        guard let bot = botProcess, bot.isRunning else { botProcess = nil; return }
        bot.terminate()
        botProcess = nil
        UserDefaults.standard.removeObject(forKey: "bz.botPid")
        AppLog.write("Telegram-бота зупинено")
    }

    func stopServer() {
        watchTimer?.invalidate()
        watchTimer = nil
        adoptionTimer?.invalidate()
        adoptionTimer = nil
        timer?.invalidate()
        timer = nil
        stopBot()
#if AGENT_MODE
        // Агент не зупиняє сервер, яким користується ще живий головний застосунок.
        let mainPid = UserDefaults.standard.integer(forKey: "bz.mainPid")
        if svitloPidAlive(mainPid) {
            serverProcess = nil
            return
        }
#endif
        serverProcess?.terminate()
        serverProcess = nil
        isServerRunning = false
        AppState.shared.isServerRunning = false
    }
}

// MARK: - Фоновий спостерігач
//
// Коли вікно закрите, дашборд у WKWebView теж закривається — і браузерні
// сповіщення з нього припиняють приходити. Тому додаток сам ходить на
// локальний сервер і показує нативні сповіщення macOS: аварійні
// відключення та стан «моєї черги».
/// Стан меню-бар віджета: іконка, короткий текст у барі та деталі для панелі.
struct MenuBarWidget {
    var symbol: String
    var barTitle: String
    var menuTitle: String
    var headline: String
    var headlineColor: NSColor
    var subline: String?
    var lines: [String]
    /// Погодинний стан світла на сьогодні (24 значення) — для шкали у віджеті.
    var dayHours: [Bool]? = nil
    var nowHour: Int = 0
    /// Погодинний стан світла на завтра (nil — ще не опубліковано).
    var tomorrowHours: [Bool]? = nil
    var tomorrowOffText: String? = nil
}

final class AppMonitor {
    private var timer: Timer?
    private var lastEmerg: Set<String>?
    private var lastPower: Bool?
    private var warnedOutage: String?

    /// Стан світла в «моїй черзі» (nil — ще не знаємо).
    private var powerOn: Bool?
    /// Час наступного відключення (хвилини від опівночі).
    private var nextOutageAt: Int?
    /// Час повернення світла, коли зараз відключення (хвилини від опівночі).
    private var returnAt: Int?
    /// Сумарні хвилини відключень сьогодні / завтра у «моїй черзі».
    private var todayOffMinutes: Int?
    private var tomorrowOffMinutes: Int?
    /// Погодинний стан світла на сьогодні (24 значення) — для шкали у віджеті.
    private var myDayHours: [Bool]?
    /// Погодинний стан світла на завтра (nil — ще не опубліковано).
    private var myTomorrowHours: [Bool]?
    /// Назва «моєї» області для віджета.
    private var myRegionName: String?

    /// AI-передбачення для прогнозування відключень
    private var lastPredictions: [String: Any]?
    private var predictionsLastUpdated: Date?

    /// AI інсайти
    private var lastInsights: [String]?

    /// Дані для віджета в меню-барі (іконка, текст, панель деталей).
    var onWidget: ((MenuBarWidget) -> Void)?

    private let interval: TimeInterval = 30

    func start() {
        stop()
        let t = Timer(timeInterval: interval, repeats: true) { [weak self] _ in
            self?.poll()
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t
        poll()
        // Сервер після запуску деякий час недоступний — повторюємо опитування
        // невдовзі, щоб віджет показав стан сам, без ручного «Оновити».
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in self?.poll() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in self?.poll() }
        startSSE()
    }

    func stop() {
        sseTask?.cancel()
        sseTask = nil
        pollDebounce?.invalidate()
        pollDebounce = nil
        timer?.invalidate()
        timer = nil
    }

    /// Позачергове опитування — для кнопки «Оновити» у віджеті.
    func refreshNow() {
        poll()
    }

    // MARK: SSE (оновлення в реальному часі)

    private var sseTask: Task<Void, Never>?
    private var pollDebounce: Timer?

    /// Тримаємо SSE-з'єднання з локальним сервером: щойно він публікує зміну
    /// графіка, одразу переопитуємо дані — віджет оновлюється сам, без кліків.
    private func startSSE() {
        sseTask?.cancel()
        sseTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.runSSEOnce()
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    private func runSSEOnce() async {
        guard let url = URL(string: "http://127.0.0.1:\(AppState.shared.port)/api/events") else { return }
        var request = URLRequest(url: url)
        request.timeoutInterval = 24 * 60 * 60
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        do {
            let (bytes, response) = try await URLSession.shared.bytes(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { return }
            for try await line in bytes.lines {
                if Task.isCancelled { break }
                if line.hasPrefix("data:") {
                    schedulePoll()
                }
            }
        } catch {
            // Сервер недоступний або з'єднання розірвано — цикл підключить заново.
        }
    }

    private func schedulePoll() {
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.pollDebounce?.invalidate()
            self.pollDebounce = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: false) { [weak self] _ in
                AppLog.write("SSE: подія від сервера — позачергове опитування")
                self?.poll()
            }
        }
    }

    // MARK: Опитування сервера

    private func poll() {
        guard AppState.shared.isServerRunning else { return }
        fetch("/api/emergencies") { [weak self] json in self?.handleEmerg(json) }
        fetch("/api/core") { [weak self] json in self?.handleCore(json) }
        fetch("/api/tomorrow") { [weak self] json in self?.handleTomorrow(json) }
        // AI prediction data
        fetch("/api/ai/predictions") { [weak self] json in self?.handlePredictions(json) }
        fetch("/api/ai/insights") { [weak self] json in self?.handleInsights(json) }
    }

    private func fetch(_ path: String, _ done: @escaping ([String: Any]) -> Void) {
        guard let url = URL(string: "http://127.0.0.1:\(AppState.shared.port)\(path)") else { return }
        var request = URLRequest(url: url)
        request.timeoutInterval = 20
        URLSession.shared.dataTask(with: request) { data, _, _ in
            guard let data,
                  let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            else { return }
            DispatchQueue.main.async { done(json) }
        }.resume()
    }

    // MARK: AI Predictions Handler

    private func handlePredictions(_ json: [String: Any]) {
        lastPredictions = json
        predictionsLastUpdated = Date()
        // Extract high-risk regions for status display
        let predictions = json["predictions"] as? [[String: Any]] ?? []
        var highRiskCount = 0
        for pred in predictions {
            if let duration = pred["predicted_duration_minutes"] as? Int,
               duration > 240 {  // > 4 hours
                highRiskCount += 1
            }
        }
        // Could use highRiskCount for status updates
        AppLog.write("AI predictions updated: \(predictions.count) regions analyzed, \(highRiskCount) high-risk")
    }

    private func handleInsights(_ json: [String: Any]) {
        lastInsights = json["insights"] as? [String] ?? []
        AppLog.write("AI insights updated: \(lastInsights?.count ?? 0) insights")
    }

    // MARK: Аварійні (екстрені) відключення

    private func handleEmerg(_ json: [String: Any]) {
        let regions = json["regions"] as? [[String: Any]] ?? []
        let active = Set(regions.filter { (($0["level"] as? Int) ?? 0) > 0 }
                            .compactMap { $0["slug"] as? String })
        lastEmerg = active
        // Сповіщення про екстрені відключення видалено за запитом користувача —
        // стан далі лише відображається у віджеті/треї.
        updateStatus()
    }

    // MARK: Стан «моєї черги»

    private func handleCore(_ json: [String: Any]) {
        guard let slug = AppState.shared.myRegion,
              let queue = AppState.shared.myQueue else {
            // Чергу знято в дашборді — віджет має показати підказку, а не старі дані.
            powerOn = nil
            nextOutageAt = nil
            returnAt = nil
            todayOffMinutes = nil
            tomorrowOffMinutes = nil
            myTomorrowHours = nil
            myDayHours = nil
            myRegionName = nil
            lastPower = nil
            updateStatus()
            return
        }
        let regions = json["regions"] as? [[String: Any]] ?? []
        guard let region = regions.first(where: { ($0["slug"] as? String) == slug }),
              (region["published"] as? Bool) == true else { return }
        let queues = region["queues"] as? [[String: Any]] ?? []
        guard let item = queues.first(where: { ($0["queue"] as? String) == queue }) else { return }
        let slots = parseSlots(item["slots"] as? [[String: Any]] ?? [])
        guard !slots.isEmpty else { return }

        let now = kyivMinutes()
        let current = currentSlot(slots, now: now)
        let isOn = current.map { $0.power } ?? true
        let next = nextOutage(slots, now: now)

        myRegionName = region["name"] as? String
        todayOffMinutes = min(1440, slots.filter { !$0.power }.reduce(0) { $0 + ($1.end - $1.start) })
        myDayHours = (0..<24).map { h in currentSlot(slots, now: h * 60 + 30)?.power ?? true }
        if isOn {
            returnAt = nil
        } else if let current, !current.power {
            returnAt = (current.end % 1440 + 1440) % 1440
        }

        // Перехід «світло зникло» / «світло повернулося».
        if let previous = lastPower, previous != isOn {
            let name = region["name"] as? String ?? slug
            if isOn {
                Notifier.send(title: "💡 Світло повернулося",
                              body: "\(name) · черга \(queue)")
            } else {
                Notifier.send(title: "🔌 Світло вимкнулось",
                              body: "\(name) · черга \(queue)")
            }
        }
        lastPower = isOn
        powerOn = isOn
        nextOutageAt = next

        // Попередження за 15 хвилин до відключення.
        if isOn, let next, next - now <= 15, next - now > 0 {
            let key = "\(slug)|\(queue)|\(next)"
            if warnedOutage != key {
                warnedOutage = key
                let name = region["name"] as? String ?? slug
                Notifier.send(title: "⚡ Скоро відключать",
                              body: "Черга \(queue) (\(name)): відключення о \(formatHM(next))")
            }
        }

        // Статус для іконки в треї.
        updateStatus()
    }

    /// Графік на завтра для «моєї черги» — лише сумарні години відключень.
    private func handleTomorrow(_ json: [String: Any]) {
        guard let slug = AppState.shared.myRegion,
              let queue = AppState.shared.myQueue else {
            tomorrowOffMinutes = nil
            myTomorrowHours = nil
            updateStatus()
            return
        }
        let regions = json["regions"] as? [[String: Any]] ?? []
        guard let region = regions.first(where: { ($0["slug"] as? String) == slug }),
              (region["published"] as? Bool) == true else {
            tomorrowOffMinutes = nil
            myTomorrowHours = nil
            updateStatus()
            return
        }
        let queues = region["queues"] as? [[String: Any]] ?? []
        guard let item = queues.first(where: { ($0["queue"] as? String) == queue }) else {
            tomorrowOffMinutes = nil
            myTomorrowHours = nil
            updateStatus()
            return
        }
        let slots = parseSlots(item["slots"] as? [[String: Any]] ?? [])
        tomorrowOffMinutes = slots.isEmpty ? nil
            : min(1440, slots.filter { !$0.power }.reduce(0) { $0 + ($1.end - $1.start) })
        myTomorrowHours = slots.isEmpty ? nil
            : (0..<24).map { h in currentSlot(slots, now: h * 60 + 30)?.power ?? true }
        updateStatus()
    }

    /// Єдине місце, де збирається стан віджета в меню-барі.
    private func updateStatus() {
        onWidget?(makeWidget())
    }

    private func makeWidget() -> MenuBarWidget {
        let now = kyivMinutes()
        let queueSet = AppState.shared.myRegion != nil && AppState.shared.myQueue != nil

        var lines: [String] = []
        if queueSet {
            if let name = myRegionName, let queue = AppState.shared.myQueue {
                lines.append("\(name) · черга \(queue)")
            }
            if let today = todayOffMinutes {
                lines.append("Сьогодні відключень: \(formatDuration(today))")
            }
            if let tomorrow = tomorrowOffMinutes {
                lines.append("Завтра відключень: \(formatDuration(tomorrow))")
            } else {
                lines.append("Завтра: графік ще не опубліковано")
            }
        }
        if !queueSet {
            lines.append("Оберіть область і чергу в дашборді (зірочка біля черги) — тут з'явиться стан світла просто зараз.")
        }

        guard queueSet, let powerOn else {
            return MenuBarWidget(
                symbol: "bolt",
                barTitle: "",
                menuTitle: "Mr. ShAnDeR",
                headline: "Стан світла невідомий",
                headlineColor: .secondaryLabelColor,
                subline: nil,
                lines: lines)
        }
        if powerOn {
            if let next = nextOutageAt {
                let diff = next - now
                return MenuBarWidget(
                    symbol: "bolt.fill",
                    barTitle: formatHM(next),
                    menuTitle: "🟢 Є світло · відключення о \(formatHM(next))",
                    headline: "🟢 Світло є",
                    headlineColor: .systemGreen,
                    subline: "Відключення о \(formatHM(next))\(diff > 0 ? " · через \(formatDuration(diff))" : "")",
                    lines: lines,
                    dayHours: myDayHours,
                    nowHour: now / 60, tomorrowHours: myTomorrowHours, tomorrowOffText: tomorrowOffMinutes.map { formatDuration($0) })
            }
            return MenuBarWidget(
                symbol: "bolt.fill",
                barTitle: "Є світло",
                menuTitle: "🟢 Є світло",
                headline: "🟢 Світло є",
                headlineColor: .systemGreen,
                subline: nil,
                lines: lines,
                dayHours: myDayHours,
                nowHour: now / 60, tomorrowHours: myTomorrowHours, tomorrowOffText: tomorrowOffMinutes.map { formatDuration($0) })
        }
        return MenuBarWidget(
            symbol: "bolt.slash.fill",
            barTitle: returnAt.map { "до \(formatHM($0))" } ?? "Без світла",
            menuTitle: returnAt.map { "🔴 Без світла · повернення о \(formatHM($0))" } ?? "🔴 Без світла",
            headline: "🔴 Зараз відключення",
            headlineColor: .systemRed,
            subline: returnAt.map { "Світло повернеться о \(formatHM($0))" },
            lines: lines,
            dayHours: myDayHours,
            nowHour: now / 60, tomorrowHours: myTomorrowHours, tomorrowOffText: tomorrowOffMinutes.map { formatDuration($0) })
    }

    private func hourWord(_ h: Int) -> String {
        let d = h % 10
        let dd = h % 100
        if d == 1 && dd != 11 { return "годину" }
        if (2...4).contains(d) && !(12...14).contains(dd) { return "години" }
        return "годин"
    }

    /// Тривалість українською: «5 годин», «2 години 15 хв», «45 хв».
    private func formatDuration(_ minutes: Int) -> String {
        if minutes <= 0 { return "0 год" }
        let h = minutes / 60
        let m = minutes % 60
        if h == 0 { return "\(m) хв" }
        return m == 0 ? "\(h) \(hourWord(h))" : "\(h) \(hourWord(h)) \(m) хв"
    }

    // MARK: Розбір графіку

    private struct Slot {
        let start: Int
        let end: Int
        let power: Bool
    }

    private func parseSlots(_ raw: [[String: Any]]) -> [Slot] {
        raw.compactMap { item in
            guard let from = item["from"] as? String,
                  let to = item["to"] as? String,
                  let start = minutes(from) else { return nil }
            var end = to == "24:00" ? 1440 : (minutes(to) ?? start)
            if end <= start { end += 1440 }   // знімок через опівноч
            return Slot(start: start, end: end, power: (item["power"] as? Bool) ?? true)
        }
        .sorted { $0.start < $1.start }
    }

    private func currentSlot(_ slots: [Slot], now: Int) -> Slot? {
        for slot in slots where now >= slot.start && now < slot.end { return slot }
        for slot in slots where slot.end > 1440
            && now + 1440 >= slot.start && now + 1440 < slot.end { return slot }
        return nil
    }

    /// Найближче відключення сьогодні (не переносимо на завтра).
    private func nextOutage(_ slots: [Slot], now: Int) -> Int? {
        var best: Int?
        for slot in slots where !slot.power {
            if slot.start >= 1440 { continue }
            if slot.start <= now { continue }
            if best == nil || slot.start < best! { best = slot.start }
        }
        return best
    }

    private func minutes(_ hhmm: String) -> Int? {
        let parts = hhmm.split(separator: ":")
        guard parts.count == 2,
              let h = Int(parts[0]), let m = Int(parts[1]) else { return nil }
        return h * 60 + m
    }

    /// Поточний час у Києві (Europe/Kyiv).
    private func kyivMinutes() -> Int {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Kyiv") ?? .current
        let parts = calendar.dateComponents([.hour, .minute], from: Date())
        return (parts.hour ?? 0) * 60 + (parts.minute ?? 0)
    }

    private func formatHM(_ minutes: Int) -> String {
        let m = ((minutes % 1440) + 1440) % 1440
        return String(format: "%02d:%02d", m / 60, m % 60)
    }
}

/// Шкала доби у віджеті: сегменти «світло / відключення» по годинах,
/// минулі години приглушені, поточна година обведена білою рамкою.
final class DayScaleView: NSView {
    var hours: [Bool] = []
    var nowHour: Int = -1

    override func draw(_ dirtyRect: NSRect) {
        guard hours.count == 24, bounds.width > 0, bounds.height > 0 else { return }
        let barHeight: CGFloat = 18
        let barY = bounds.height - barHeight
        let gap: CGFloat = 3
        let cellWidth = (bounds.width - gap * 23) / 24
        for hour in 0..<24 {
            let rect = NSRect(x: CGFloat(hour) * (cellWidth + gap), y: barY, width: cellWidth, height: barHeight)
            let path = NSBezierPath(roundedRect: rect, xRadius: 5, yRadius: 5)
            let color: NSColor = hours[hour]
                ? NSColor(calibratedRed: 0.0, green: 0.85, blue: 1.0, alpha: 1)
                : NSColor(calibratedRed: 1.0, green: 0.18, blue: 0.45, alpha: 1)
            color.withAlphaComponent(hour < nowHour ? 0.35 : 1).setFill()
            path.fill()
            if hour == nowHour {
                NSColor.white.setStroke()
                path.lineWidth = 1.5
                path.stroke()
            }
        }
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedSystemFont(ofSize: 9, weight: .medium),
            .foregroundColor: NSColor(calibratedRed: 0.81, green: 0.93, blue: 1.0, alpha: 0.65),
        ]
        for (label, hour) in [("00", 0), ("06", 6), ("12", 12), ("18", 18), ("24", 24)] {
            let text = NSAttributedString(string: label, attributes: attrs)
            let textWidth = text.size().width
            var x = CGFloat(hour) * (bounds.width / 24) - textWidth / 2
            x = max(0, min(x, bounds.width - textWidth))
            text.draw(at: NSPoint(x: x, y: 2))
        }
    }
}

/// Вміст панелі віджета: стан світла текстом і кнопки дій.
/// Лейбли належать делегату (їх оновлює AppMonitor), тут лише компонуємо вигляд.
final class WidgetViewController: NSViewController {
    private let headlineLabel: NSTextField
    private let subLabel: NSTextField
    private let detailLabel: NSTextField
    private let scaleView = DayScaleView()

    enum Day { case today, tomorrow }
    private(set) var selectedDay: Day = .today
    var onDayChanged: (() -> Void)?

    private lazy var dayControl: NSSegmentedControl = {
        let control = NSSegmentedControl(labels: ["Сьогодні", "Завтра"], trackingMode: .selectOne, target: self, action: #selector(dayChanged))
        control.selectedSegment = 0
        control.font = .monospacedSystemFont(ofSize: 12, weight: .bold)
        control.appearance = NSAppearance(named: .darkAqua)
        return control
    }()

    init(headlineLabel: NSTextField, subLabel: NSTextField,
         detailLabel: NSTextField) {
        self.headlineLabel = headlineLabel
        self.subLabel = subLabel
        self.detailLabel = detailLabel
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    override func loadView() {
        let container = NSView()
        container.translatesAutoresizingMaskIntoConstraints = false
        // Ретро LED-панель: темний діагональний градієнт рожевий → ціан → navy.
        container.wantsLayer = true
        if let layer = container.layer {
            let grad = CAGradientLayer()
            grad.frame = container.bounds
            grad.autoresizingMask = [.layerWidthSizable, .layerHeightSizable]
            grad.startPoint = CGPoint(x: 0, y: 0)
            grad.endPoint = CGPoint(x: 1, y: 1)
            grad.locations = [0, 0.55, 1]
            grad.colors = [
                NSColor(calibratedRed: 0.20, green: 0.05, blue: 0.17, alpha: 1).cgColor,
                NSColor(calibratedRed: 0.03, green: 0.10, blue: 0.16, alpha: 1).cgColor,
                NSColor(calibratedRed: 0.04, green: 0.05, blue: 0.09, alpha: 1).cgColor,
            ]
            layer.addSublayer(grad)
        }

        let title = NSTextField(labelWithString: "Mr. ShAnDeR")
        title.font = .monospacedSystemFont(ofSize: 11, weight: .bold)
        title.textColor = NSColor(calibratedRed: 0.81, green: 0.93, blue: 1.0, alpha: 0.65)

        headlineLabel.font = .monospacedSystemFont(ofSize: 17, weight: .bold)
        headlineLabel.textColor = .white
        headlineLabel.maximumNumberOfLines = 2

        subLabel.font = .monospacedSystemFont(ofSize: 13, weight: .semibold)
        subLabel.textColor = NSColor(calibratedRed: 1, green: 1, blue: 1, alpha: 0.92)
        subLabel.maximumNumberOfLines = 2

        let separator = NSBox()
        separator.boxType = .separator

        detailLabel.font = .monospacedSystemFont(ofSize: 12.5, weight: .regular)
        detailLabel.textColor = NSColor(calibratedRed: 0.81, green: 0.93, blue: 1.0, alpha: 0.78)
        detailLabel.maximumNumberOfLines = 0
        detailLabel.lineBreakMode = .byWordWrapping
        detailLabel.usesSingleLineMode = false

        let stack = NSStackView(views: [title, headlineLabel, subLabel, scaleView, separator, detailLabel, dayControl])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(stack)

        for label in [title, headlineLabel, subLabel, detailLabel] {
            label.translatesAutoresizingMaskIntoConstraints = false
            label.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        separator.translatesAutoresizingMaskIntoConstraints = false
        separator.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        separator.heightAnchor.constraint(equalToConstant: 1).isActive = true
        scaleView.translatesAutoresizingMaskIntoConstraints = false
        scaleView.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        scaleView.heightAnchor.constraint(equalToConstant: 34).isActive = true

        NSLayoutConstraint.activate([
            container.widthAnchor.constraint(equalToConstant: 320),
            stack.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -16),
            stack.topAnchor.constraint(equalTo: container.topAnchor, constant: 14),
            stack.bottomAnchor.constraint(equalTo: container.bottomAnchor, constant: -14),
        ])
        view = container
    }

    @objc private func dayChanged() {
        selectedDay = dayControl.selectedSegment == 1 ? .tomorrow : .today
        onDayChanged?()
    }

    func setTomorrowEnabled(_ enabled: Bool) {
        dayControl.setEnabled(enabled, forSegment: 1)
        if !enabled && selectedDay == .tomorrow {
            selectedDay = .today
            dayControl.selectedSegment = 0
        }
    }

    func setScale(hours: [Bool]?, nowHour: Int) {
        scaleView.hours = hours ?? []
        scaleView.nowHour = nowHour
        scaleView.isHidden = hours == nil
        scaleView.needsDisplay = true
    }

}

// MARK: - WebView
struct WebView: NSViewRepresentable {
    let url: URL

    /// Чистимо кеш один раз за час життя процесу, а не при кожному створенні
    /// WebView — інакше відкриття вікна з трею гальмується на дисковій операції.
    private static var clearedWebsiteData = false

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")

        // Після оновлення додатка WKWebView не повинен показувати старий dashboard.html.
        // localStorage (моя черга, знімок змін) при цьому не чистимо.
        if !Self.clearedWebsiteData {
            Self.clearedWebsiteData = true
            WKWebsiteDataStore.default().removeData(
                ofTypes: [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache],
                modifiedSince: .distantPast
            ) {}
        }

        // Міст між веб-сповіщеннями та нативними macOS-сповіщеннями.
        // Також синхронізуємо «мою чергу», щоб нативний спостерігач
        // міг рахувати стан світла, коли вікно закрите (додаток у треї).
        let appVersion = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
        let js = """
        (function(){
          window.__SVITLO_APP_VERSION__ = '\(appVersion)';
          window.__SVITLO_NATIVE__ = true;
          var handler = window.webkit && window.webkit.messageHandlers
                       && window.webkit.messageHandlers.showNotification;
          function post(msg){ try{ if(handler) handler.postMessage(msg); }catch(e){} }

          // Нативні сповіщення macOS замість браузерних: сторінка має
          // бачити permission === 'granted', інакше вона не створює сповіщення.
          if(window.Notification){
            var Fake = function(title, options){
              options = options || {};
              post({type:'notify', title:String(title),
                    body: options.body ? String(options.body) : ''});
              return {close:function(){}, addEventListener:function(){},
                      removeEventListener:function(){}};
            };
            Fake.requestPermission = function(cb){
              var p = Promise.resolve('granted');
              if(typeof cb === 'function'){ p.then(cb); }
              return p;
            };
            try{
              Object.defineProperty(Fake, 'permission',
                {get:function(){ return 'granted'; }, configurable:true});
            }catch(e){}
            window.Notification = Fake;
          }

          // Синхронізуємо «мою чергу» з нативним кодом.
          var last = null;
          function syncPrefs(){
            var region = localStorage.getItem('bz_my_region') || '';
            var queue  = localStorage.getItem('bz_my_queue')  || '';
            var key = region + '|' + queue;
            if(key === last) return;
            last = key;
            post({type:'prefs', region:region, queue:queue});
          }
          // macOS-специфічне виправлення: у WKWebView localStorage можуть
          // залишитися старі NEW-позначки разом із UPDATED. Прибираємо їх
          // ще до завантаження дашборду, щоб статус не відкочувався на «новий».
          try {
            var nk = 'bz_sched_new_v2', uk = 'bz_sched_updated_v2';
            var nm = JSON.parse(localStorage.getItem(nk) || '{}');
            var um = JSON.parse(localStorage.getItem(uk) || '{}');
            var dirty = false;
            Object.keys(nm).forEach(function(k){
              if(Object.prototype.hasOwnProperty.call(um, k)){ delete nm[k]; dirty = true; }
            });
            if(dirty) localStorage.setItem(nk, JSON.stringify(nm));
          } catch(e){}

          syncPrefs();
          setInterval(syncPrefs, 3000);
        })();
        """
        let userScript = WKUserScript(source: js, injectionTime: .atDocumentStart, forMainFrameOnly: false)

        let contentController = WKUserContentController()
        contentController.addUserScript(userScript)
        contentController.add(context.coordinator, name: "showNotification")
        config.userContentController = contentController

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.allowsMagnification = true
        webView.uiDelegate = context.coordinator
        context.coordinator.attach(webView)
        webView.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
        return webView
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKScriptMessageHandler, WKUIDelegate {
        /// Події фонової моніторингу (AppMonitor), які не дублюємо з веб-містка:
        /// перші дві вже показує агент, сповіщення про екстрені — видалено.
        private static let monitorEvents = [
            "⚡ Скоро відключать",
            "💡 Світло повернулося",
            "🚨 Екстрені відключення",
        ]

        private weak var webView: WKWebView?
        private var refreshObserver: NSObjectProtocol?

        deinit {
            if let refreshObserver {
                NotificationCenter.default.removeObserver(refreshObserver)
            }
        }

        func attach(_ webView: WKWebView) {
            self.webView = webView
            refreshObserver = NotificationCenter.default.addObserver(
                forName: .refresh, object: nil, queue: .main
            ) { [weak webView] _ in
                guard let webView else { return }
                // Не перезавантажуємо весь документ: це перезапускає всі
                // вхідні анімації й виглядає як зависання. Оновлюємо дані на місці.
                let js = """
                (function(){
                  try {
                    if (typeof window.refresh === 'function') {
                      window.refresh(true);
                      return true;
                    }
                  } catch (e) {}
                  return false;
                })()
                """
                webView.evaluateJavaScript(js) { result, _ in
                    let updated = (result as? Bool) ?? false
                    if !updated { webView.reload() }
                }
            }
        }

        /// window.open(...) зі сторінки (напр. кнопка оновлення без Electron-містка):
        /// WKWebView сам по собі нічого не відкриває — відкриваємо у браузері зовні.
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = navigationAction.request.url {
                NSWorkspace.shared.open(url)
            }
            return nil
        }

        /// JS confirm() у WKWebView без цього обробника мовчки повертає false —
        /// кнопки з підтвердженням (очистити історію, видалити тему) не спрацьовували.
        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo,
                     completionHandler: @escaping (Bool) -> Void) {
            let alert = NSAlert()
            alert.messageText = message
            alert.alertStyle = .informational
            alert.addButton(withTitle: "Підтвердити")
            alert.addButton(withTitle: "Скасувати")
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }

        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo,
                     completionHandler: @escaping () -> Void) {
            let alert = NSAlert()
            alert.messageText = message
            alert.alertStyle = .informational
            alert.addButton(withTitle: "OK")
            alert.runModal()
            completionHandler()
        }

        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String,
                     defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                     completionHandler: @escaping (String?) -> Void) {
            let alert = NSAlert()
            alert.messageText = prompt
            alert.alertStyle = .informational
            let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
            field.stringValue = defaultText ?? ""
            alert.accessoryView = field
            alert.addButton(withTitle: "OK")
            alert.addButton(withTitle: "Скасувати")
            let accepted = alert.runModal() == .alertFirstButtonReturn
            completionHandler(accepted ? field.stringValue : nil)
        }

        /// Живе оновлення з git: качає zipball коміту, міняє файли дашборда/сервера
        /// у теці даних і перезапускає сервер — без перевстановлення застосунку.
        /// Маркер .git-update-marker не дає старту сервера затерти застосовані файли бандлом.
        private func applyGitUpdate(sha: String) {
            let done = { (ok: Bool) in
                DispatchQueue.main.async { [weak self] in
                    self?.webView?.evaluateJavaScript("window.__svitloUpdateDone && window.__svitloUpdateDone(\(ok))") { _, _ in }
                }
            }
            guard let url = URL(string: "https://api.github.com/repos/zasadiuk95alex-ui/SvitloDASH/zipball/\(sha)") else {
                done(false); return
            }
            var req = URLRequest(url: url)
            req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
            URLSession.shared.downloadTask(with: req) { tmpURL, _, err in
                guard let tmpURL, err == nil else { done(false); return }
                let fm = FileManager.default
                let ext = fm.temporaryDirectory.appendingPathComponent("svitlo-update-\(sha.prefix(12))")
                try? fm.removeItem(at: ext)
                try? fm.createDirectory(at: ext, withIntermediateDirectories: true)
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
                proc.arguments = ["-xk", tmpURL.path, ext.path]
                proc.standardOutput = FileHandle.nullDevice
                proc.standardError = FileHandle.nullDevice
                do { try proc.run(); proc.waitUntilExit() } catch { done(false); return }
                guard proc.terminationStatus == 0,
                      let top = try? fm.contentsOfDirectory(at: ext, includingPropertiesForKeys: nil).first else {
                    done(false); return
                }
                let srcServer = top.appendingPathComponent("update")
                let support = ViewModel.dataDirectory
                func copyTree(_ name: String) {
                    let src = srcServer.appendingPathComponent(name)
                    let dst = support.appendingPathComponent(name)
                    guard fm.fileExists(atPath: src.path) else { return }
                    try? fm.removeItem(at: dst)
                    try? fm.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try? fm.copyItem(at: src, to: dst)
                }
                copyTree("static")
                copyTree("app")
                for name in ["serve.py", "bezsvitla_api.py", "emergency_api.py", "telegram_gpv.py", "telegram_bot.py", "requirements.txt", "dashboard.html"] {
                    let src = name == "dashboard.html"
                        ? srcServer.appendingPathComponent("static/dashboard.html")
                        : srcServer.appendingPathComponent(name)
                    let dst = support.appendingPathComponent(name)
                    guard fm.fileExists(atPath: src.path) else { continue }
                    try? fm.removeItem(at: dst)
                    try? fm.copyItem(at: src, to: dst)
                }
                var appliedVersion = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
                if let data = try? Data(contentsOf: top.appendingPathComponent("Windows 11/package.json")),
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   let v = obj["version"] as? String, !v.isEmpty {
                    appliedVersion = v
                }
                try? "\(sha)|\(appliedVersion)".write(to: support.appendingPathComponent(".git-update-marker"), atomically: true, encoding: .utf8)
                try? fm.removeItem(at: ext)
                DispatchQueue.main.async {
                    AppLog.write("Git-оновлення застосовано (коміт \(sha.prefix(12))), перезапускаю сервер")
                    AppState.shared.stopServer?()
                    AppState.shared.vm.startServer()
                }
                done(true)
            }.resume()
        }

        func userContentController(_ userContentController: WKUserContentController,
                                   didReceive message: WKScriptMessage) {
            guard let dict = message.body as? [String: Any] else { return }
            switch dict["type"] as? String {
            case "notify":
                let title = dict["title"] as? String ?? ""
                let body = dict["body"] as? String ?? ""
                let covered = Coordinator.monitorEvents.contains { title.hasPrefix($0) }
                guard !covered else { return }
                Notifier.send(title: title, body: body)
            case "apply-git-update":
                let sha = dict["sha"] as? String ?? ""
                guard !sha.isEmpty else { return }
                applyGitUpdate(sha: sha)
            case "prefs":
                let region = dict["region"] as? String ?? ""
                let queue = dict["queue"] as? String ?? ""
                AppState.shared.myRegion = region.isEmpty ? nil : region
                AppState.shared.myQueue = queue.isEmpty ? nil : queue
            default:
                break
            }
        }
    }
}

// MARK: - Головне вікно
struct MainWindow: View {
    @ObservedObject var vm: ViewModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        ZStack {
            Color(NSColor.windowBackgroundColor).ignoresSafeArea()
            if let error = vm.startupError {
                VStack(spacing: 12) {
                    Image(systemName: "bolt.slash.fill").font(.system(size: 44))
                    Text("Без світла").font(.title2).bold()
                    Text(error)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: 460)
                }
                .padding(32)
            } else if !vm.isServerRunning {
                VStack(spacing: 14) {
                    ProgressView()
                        .controlSize(.large)
                    Text("Без світла").font(.title2).bold()
                    Text(vm.status)
                        .foregroundStyle(.secondary)
                    Text("Перший запуск може тривати: встановлюються Python-залежності.")
                        .font(.caption)
                        .foregroundStyle(.tertiary)
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: 420)
                }
                .padding(32)
            } else {
                WebView(url: URL(string: "http://127.0.0.1:\(vm.port)/dashboard.html")!)
            }
        }
        .frame(minWidth: 960, minHeight: 700)
        .onAppear {
            AppLog.write("Вікно з'явилося")
            AppState.shared.openMainWindow = { openWindow(id: "main") }
            vm.startServer()
        }
    }
}

// MARK: - AppDelegate (меню-бар / трей)
final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    private var statusItem: NSStatusItem?
    private var statusMenu: NSMenu?
    private let monitor = AppMonitor()
    private var statusSymbol = "bolt"
    private var statusTitle = "Без світла"
    private var widgetData: MenuBarWidget?
    private var widgetVC: WidgetViewController?
    private let widgetPopover = NSPopover()
    private let widgetHeadlineLabel = NSTextField(labelWithString: "")
    private let widgetSubLabel = NSTextField(labelWithString: "")
    private let widgetDetailLabel = NSTextField(labelWithString: "")

    func applicationDidFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
        Notifier.requestPermission()
#if AGENT_MODE
        // Фоновий віджет: без вікна й Dock-іконки, живе після закриття застосунку.
        if let existing = UserDefaults.standard.object(forKey: "bz.agentPid") as? Int,
           existing > 0, existing != Int(ProcessInfo.processInfo.processIdentifier),
           svitloPidAlive(existing) {
            AppLog.write("Інший віджет уже працює (pid \(existing)) — виходжу, щоб не дублювати іконку")
            exit(0)
        }
        NSApp.setActivationPolicy(.accessory)
        UserDefaults.standard.set(Int(ProcessInfo.processInfo.processIdentifier), forKey: "bz.agentPid")
        setupTray()
        monitor.onWidget = { [weak self] widget in
            DispatchQueue.main.async { self?.applyWidget(widget) }
        }
        monitor.start()
        AppState.shared.vm.startServer()
        AppLog.write("Фоновий віджет запущено")
#else
        let existingMain = UserDefaults.standard.integer(forKey: "bz.mainPid")
        if existingMain > 0, existingMain != Int(ProcessInfo.processInfo.processIdentifier),
           svitloPidAlive(existingMain) {
            AppLog.write("Інший екземпляр застосунку вже працює (pid \(existingMain)) — виходжу")
            exit(0)
        }
        UserDefaults.standard.set(Int(ProcessInfo.processInfo.processIdentifier), forKey: "bz.mainPid")
        installLoginAgent()
        if spawnWidgetAgentIfNeeded() {
            AppLog.write("Додаток запущено, віджет працює фоновим процесом")
        } else {
            // Запасний варіант, якщо агент із бандла недоступний.
            setupTray()
            monitor.onWidget = { [weak self] widget in
                DispatchQueue.main.async { self?.applyWidget(widget) }
            }
            monitor.start()
            AppLog.write("Додаток запущено, трей на місці")
        }
#endif
    }

    // Вікно можна закривати — додаток лишається в треї та надсилає сповіщення.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // Клік по іконці в Dock, коли немає відкритих вікон.
    func applicationShouldHandleReopen(_ sender: NSApplication,
                                       hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showWindow() }
        return true
    }

    // Запит macOS про дозвіл показуємо, коли додаток активний —
    // тоді користувач бачить діалог.
    func applicationDidBecomeActive(_ notification: Notification) {
#if !AGENT_MODE
        // Якщо фоновий агент завершився — піднімаємо його знову.
        _ = spawnWidgetAgentIfNeeded()
#endif
        if AppState.shared.notificationStatus == .notDetermined {
            Notifier.requestPermission()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppLog.write("Додаток завершується")
        monitor.stop()
        AppState.shared.stopServer?()
    }

    /// Встановлює автозапуск віджета при вході в систему (LaunchAgent у
    /// ~/Library/LaunchAgents). Агент стартує без головного застосунку,
    /// а launchd перезапускає його після аварійного завершення.
    private func installLoginAgent() {
        let agentPath = Bundle.main.bundlePath + "/Contents/MacOS/SvitloAgent"
        guard FileManager.default.isExecutableFile(atPath: agentPath) else { return }
        let plistURL = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/ua.svitlo.widget.plist")
        let logPath = ViewModel.dataDirectory.appendingPathComponent("agent.log").path
        let plist = """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTDs/PropertyList-1.0.dtd" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>Label</key>
            <string>ua.svitlo.widget</string>
            <key>ProgramArguments</key>
            <array>
                <string>\(agentPath)</string>
            </array>
            <key>RunAtLoad</key>
            <true/>
            <key>KeepAlive</key>
            <dict>
                <key>SuccessfulExit</key>
                <false/>
            </dict>
            <key>ThrottleInterval</key>
            <integer>10</integer>
            <key>StandardOutPath</key>
            <string>\(logPath)</string>
            <key>StandardErrorPath</key>
            <string>\(logPath)</string>
        </dict>
        </plist>
        """
        do {
            try FileManager.default.createDirectory(at: plistURL.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            try plist.write(to: plistURL, atomically: true, encoding: .utf8)
        } catch {
            AppLog.write("Не вдалося записати LaunchAgent: \(error)")
            return
        }
        let uid = getuid()
        runLaunchctl(["bootout", "gui/\(uid)/ua.svitlo.widget"])
        runLaunchctl(["bootstrap", "gui/\(uid)", plistURL.path])
        AppLog.write("Автозапуск віджета встановлено (LaunchAgent)")
    }

    private func runLaunchctl(_ args: [String]) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = args
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try? process.run()
        process.waitUntilExit()
    }

    /// Запускає фоновий процес віджета (SvitloAgent), якщо він не працює.
    /// Агент тримає іконку в меню-барі та локальний сервер, тож віджет
    /// продовжує працювати після повного виходу з головного застосунку.
    private func spawnWidgetAgentIfNeeded() -> Bool {
        let agentPath = Bundle.main.bundlePath + "/Contents/MacOS/SvitloAgent"
        guard FileManager.default.isExecutableFile(atPath: agentPath) else { return false }
        func agentAlive() -> Bool {
            if let pid = UserDefaults.standard.object(forKey: "bz.agentPid") as? Int,
               svitloPidAlive(pid) { return true }
            return false
        }
        if agentAlive() { return true }
        // LaunchAgent міг щойно стартувати — даємо йому трохи часу записати pid,
        // щоб не плодити другий екземпляр вручну.
        for _ in 0..<15 {
            Thread.sleep(forTimeInterval: 0.2)
            if agentAlive() { return true }
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: agentPath)
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            UserDefaults.standard.set(Int(process.processIdentifier), forKey: "bz.agentPid")
            AppLog.write("Агент віджета запущено (pid \(process.processIdentifier))")
            return true
        } catch {
            AppLog.write("Не вдалося запустити агент віджета: \(error)")
            return false
        }
    }

    // MARK: Трей

    private func setupTray() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        item.button?.image = NSImage(systemSymbolName: statusSymbol,
                                     accessibilityDescription: "Svitlo")
        item.button?.image?.isTemplate = true
        item.button?.toolTip = "Svitlo — відключення світла"
        item.button?.action = #selector(statusItemClicked)
        item.button?.target = self

        let menu = NSMenu()
        statusMenu = menu
        menu.addItem(header("Без світла"))
        menu.addItem(.separator())
        let open = NSMenuItem(title: "Відкрити застосунок",
                              action: #selector(openApp), keyEquivalent: "")
        open.target = self
        menu.addItem(open)
#if !AGENT_MODE
        let hide = NSMenuItem(title: "Сховати в трею",
                              action: #selector(hideApp), keyEquivalent: "")
        hide.target = self
        menu.addItem(hide)
#endif
        let refresh = NSMenuItem(title: "Оновити дані",
                                 action: #selector(refreshData), keyEquivalent: "")
        refresh.target = self
        menu.addItem(refresh)
        menu.addItem(.separator())
        let toggle = NSMenuItem(title: "Сповіщення",
                                action: #selector(toggleNotifications), keyEquivalent: "")
        toggle.target = self
        menu.addItem(toggle)
        // macOS міг заблокувати сповіщення — тоді показуємо пряме посилання
        // на Системні налаштування, щоб користувач міг їх увімкнути.
        let settings = NSMenuItem(title: "Дозволити сповіщення в macOS…",
                                  action: #selector(openNotificationSettings), keyEquivalent: "")
        settings.target = self
        settings.tag = 101
        menu.addItem(settings)
        let telegram = NSMenuItem(title: "Telegram-бот: налаштувати…",
                                  action: #selector(openTelegramConfig), keyEquivalent: "")
        telegram.target = self
        telegram.tag = 103
        menu.addItem(telegram)
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Вийти", action: #selector(quitApp), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)

        // Меню не призначаємо напряму: лівий клік відкриває панель віджета,
        // правий клік показує це меню вручну (див. statusItemClicked).
        setupWidgetPopover()
        // До першого опитування панель не порожня, а з нейтральним станом.
        applyWidget(MenuBarWidget(symbol: "bolt", barTitle: "", menuTitle: "Mr. ShAnDeR",
                                  headline: "Стан світла невідомий",
                                  headlineColor: .secondaryLabelColor,
                                  subline: nil, lines: []))
        refreshMenu()
    }

    private func header(_ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        return item
    }

    private func applyWidget(_ widget: MenuBarWidget) {
        statusSymbol = widget.symbol
        statusTitle = widget.menuTitle
        widgetData = widget
        if let button = statusItem?.button {
            let base = NSImage(systemSymbolName: widget.symbol, accessibilityDescription: "Svitlo")
            // Іконка кольорова за станом: відключення — червона, світло є — помаранчева.
            let tint: NSColor? = widget.symbol == "bolt.slash.fill" ? .systemRed
                : (widget.symbol == "bolt.fill" ? .systemOrange : nil)
            if let tint, let base {
                button.image = base.withSymbolConfiguration(NSImage.SymbolConfiguration(paletteColors: [tint]))
                button.image?.isTemplate = false
            } else {
                button.image = base
                button.image?.isTemplate = true
            }
            button.title = widget.barTitle
            button.toolTip = widget.menuTitle
        }
        updateWidgetLabels()
        refreshMenu()
    }

    // MARK: Віджет (панель за кліком у меню-барі)

    private func setupWidgetPopover() {
        widgetPopover.behavior = .transient
        widgetPopover.animates = true
        let vc = WidgetViewController(
            headlineLabel: widgetHeadlineLabel,
            subLabel: widgetSubLabel,
            detailLabel: widgetDetailLabel)
        vc.onDayChanged = { [weak self] in self?.updateWidgetLabels() }
        widgetVC = vc
        widgetPopover.contentViewController = vc
    }

    private func updateWidgetLabels() {
        guard let widget = widgetData else { return }
        widgetVC?.setTomorrowEnabled(widget.tomorrowHours != nil)
        let showingTomorrow = widgetVC?.selectedDay == .tomorrow && widget.tomorrowHours != nil
        if showingTomorrow {
            widgetHeadlineLabel.stringValue = "Графік на завтра"
            widgetHeadlineLabel.textColor = .labelColor
            let offText = widget.tomorrowOffText.map { "Відключень на завтра: \($0)" } ?? ""
            widgetSubLabel.stringValue = offText
            widgetSubLabel.isHidden = offText.isEmpty
            widgetVC?.setScale(hours: widget.tomorrowHours, nowHour: -1)
        } else {
            widgetHeadlineLabel.stringValue = widget.headline
            widgetHeadlineLabel.textColor = widget.headlineColor
            widgetSubLabel.stringValue = widget.subline ?? ""
            widgetSubLabel.isHidden = (widget.subline ?? "").isEmpty
            widgetVC?.setScale(hours: widget.dayHours, nowHour: widget.nowHour)
        }
        widgetDetailLabel.stringValue = widget.lines.joined(separator: "\n")
    }

    /// Лівий клік — панель віджета, правий клік (або Ctrl+клік) — меню трею.
    @objc private func statusItemClicked() {
        guard let item = statusItem else { return }
        if let event = NSApp.currentEvent,
           event.type == .rightMouseDown || event.type == .otherMouseDown
            || event.modifierFlags.contains(.control) {
            if let menu = statusMenu, let button = item.button {
                NSMenu.popUpContextMenu(menu, with: event, for: button)
            }
            return
        }
        toggleWidgetPopover()
    }

    private func toggleWidgetPopover() {
        guard let button = statusItem?.button else { return }
        if widgetPopover.isShown {
            widgetPopover.performClose(nil)
            return
        }
        updateWidgetLabels()
        // Дані мають бути свіжими одразу при відкритті — без кнопки «Оновити».
        monitor.refreshNow()
        NSApp.activate(ignoringOtherApps: true)
        widgetPopover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
    }

    private func refreshMenu() {
        guard let menu = statusMenu else { return }
        menu.items.first?.title = statusTitle
        for item in menu.items where item.action == #selector(toggleNotifications) {
            item.state = AppState.shared.notificationsEnabled ? .on : .off
        }
        // Пункт «Дозволити…» потрібен лише коли macOS ще не дозволив
        // сповіщення або заборонив їх.
        for item in menu.items where item.tag == 101 {
            item.isHidden = AppState.shared.notificationsAllowed
        }
    }

    @objc private func openTelegramConfig() {
        let path = ViewModel.dataDirectory.appendingPathComponent("data/telegram_config.json")
        if !FileManager.default.fileExists(atPath: path.path) {
            let template = """
            {
              "bot_token": "",
              "admin_ids": [],
              "notify": {"schedule": true, "blackout": true, "queue": true, "system": true},
              "regions": []
            }
            """
            try? template.write(to: path, atomically: true, encoding: .utf8)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
        }
        let editor = URL(fileURLWithPath: "/System/Applications/TextEdit.app")
        let config = NSWorkspace.OpenConfiguration()
        NSWorkspace.shared.open([path], withApplicationAt: editor,
                                configuration: config, completionHandler: nil)
    }

    @objc private func openApp() {
        showWindow()
    }

    @objc private func hideApp() {
        NSApp.windows.forEach { $0.orderOut(nil) }
        NSApp.hide(nil)
    }

    @objc private func refreshData() {
        guard let url = URL(string: "http://127.0.0.1:\(AppState.shared.port)/api/refresh")
        else { return }
        URLSession.shared.dataTask(with: url) { _, response, error in
            DispatchQueue.main.async {
                if let error {
                    Notifier.send(title: "⚠️ Не вдалося оновити дані",
                                  body: error.localizedDescription)
                    return
                }
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                guard code == 200 else {
                    Notifier.send(title: "⚠️ Не вдалося оновити дані",
                                  body: "Сервер відповів кодом \(code)")
                    return
                }
                // Оновлюємо дашборд, якщо вікно відкрите.
                NotificationCenter.default.post(name: .refresh, object: nil)
            }
        }.resume()
    }

    @objc private func toggleNotifications() {
        // macOS ще не спитував або заблокував — спершу показуємо запит
        // (або одразу ведемо в Системні налаштування).
        switch AppState.shared.notificationStatus {
        case .notDetermined:
            Notifier.requestPermission()
            return
        case .denied:
            openNotificationSettings()
            return
        default:
            break
        }
        AppState.shared.notificationsEnabled.toggle()
        refreshMenu()
        if AppState.shared.notificationsEnabled {
            Notifier.send(title: "🔔 Сповіщення увімкнено",
                          body: "Додаток повідомить про відключення світла")
        } else {
            Notifier.send(title: "🔕 Сповіщення вимкнено", body: "")
        }
    }

    /// Відкрити «Системні налаштування → Сповіщення».
    @objc private func openNotificationSettings() {
        if AppState.shared.notificationStatus == .notDetermined {
            Notifier.requestPermission()
            return
        }
        guard let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension")
        else { return }
        NSWorkspace.shared.open(url)
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

#if AGENT_MODE
    /// Запускає головний застосунок напряму бінарником: через LaunchServices
    /// запит піде цьому процесу-агенту (той самий bundle id), а не новому вікну.
    private func launchMainApp() {
        let mainPid = UserDefaults.standard.integer(forKey: "bz.mainPid")
        if svitloPidAlive(mainPid),
           let running = NSRunningApplication(processIdentifier: pid_t(mainPid)) {
            running.activate()
            return
        }
        let mainPath = Bundle.main.bundlePath + "/Contents/MacOS/SvitloDash"
        let process = Process()
        process.executableURL = URL(fileURLWithPath: mainPath)
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try? process.run()
    }
#endif

    private func showWindow() {
#if AGENT_MODE
        // Агент не має власного вікна — запускаємо головний застосунок.
        launchMainApp()
        return
#endif
        NSApp.activate(ignoringOtherApps: true)
        if let visible = NSApp.windows.first(where: { $0.isVisible && $0.canBecomeMain }) {
            visible.makeKeyAndOrderFront(nil)
            return
        }
        if let open = AppState.shared.openMainWindow {
            open()
            return
        }
        // Сцена ще не створила вікно (додаток запущено з термінала) —
        // показуємо вікно вручну.
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 760),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Без світла"
        window.contentView = NSHostingView(rootView: MainWindow(vm: AppState.shared.vm))
        window.center()
        window.makeKeyAndOrderFront(nil)
    }

    // MARK: UNUserNotificationCenterDelegate

    // Показуємо сповіщення, навіть якщо додаток активний.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler:
                                    @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound, .list])
    }

    // Клік по сповіщенню — відкриваємо вікно.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        DispatchQueue.main.async { [weak self] in self?.showWindow() }
        completionHandler()
    }
}

// MARK: - Вікно «Про застосунок» / «Довідка»

enum InfoKind {
    case about
    case help
}

/// Одне вікно для «Про застосунок» і «Довідки» — обидва повністю українською.
final class InfoWindowController {
    static let shared = InfoWindowController()
    private var window: NSWindow?

    func show(_ kind: InfoKind) {
        let hosting = NSHostingView(rootView: InfoView(kind: kind))
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 640, height: 720),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = kind == .about ? "Про «Без світла»" : "Довідка «Без світла»"
        window.contentView = hosting
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 520, height: 480)
        self.window?.close()
        self.window = window
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

struct InfoView: View {
    let kind: InfoKind

    private var version: String {
        let short = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "—"
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? ""
        return build.isEmpty ? short : "\(short) (\(build))"
    }

    private var dataDirectory: String {
        ViewModel.dataDirectory.path
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                header
                Divider()
                if kind == .about {
                    aboutBody
                } else {
                    helpBody
                }
                Divider()
                footer
            }
            .padding(24)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(minWidth: 520, minHeight: 480)
    }

    private var header: some View {
        HStack(alignment: .top, spacing: 16) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 76, height: 76)
            VStack(alignment: .leading, spacing: 4) {
                Text("Без світла")
                    .font(.system(size: 32, weight: .heavy, design: .rounded))
                    .bold()
                Text(kind == .about
                     ? "Графіки відключень електроенергії"
                     : "Довідка користувача")
                    .foregroundStyle(.secondary)
                Text("Версія \(version)")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
    }

    // MARK: Про застосунок

    @ViewBuilder
    private var aboutBody: some View {
        section(
            "Призначення",
            """
            «Без світла» — неофіційний застосунок для перегляду погодинних графіків \
            відключень електроенергії за областями України. Він запускає локальний \
            сервер на вашому Mac і показує дашборд у вбудованому вікні. Інтернет \
            потрібен лише для отримання даних — усе інше працює локально.
            """
        )
        section(
            "Можливості",
            """
            • Графіки за областями та чергами на сьогодні й на завтра.
            • «Моя черга»: поточна година, наступне відключення та повернення світла.
            • Сповіщення macOS: зміна графіка, «⚡ Скоро відключать» за 15 хвилин, \
            «💡 Світло повернулося» та аварійні відключення.
            • Фонова робота з іконкою в меню-барі — навіть коли вікно закрито. \
            Біля іконки видно статус світла, а клік відкриває віджет із деталями.
            • JSON для Google Home / Calendar: «Сьогодні», «Завтра» або «Обидва». \
            Якщо графік області ще не опубліковано, копіюється заглушка з 12 черг \
            (1.1–6.2) і порожніми днями 0–6.
            • Офлайн-кеш: останні графіки видно навіть без мережі.
            • Теми: системна, світла, темна.
            """
        )
        section(
            "Джерела даних",
            """
            • bezsvitla.com.ua — основні графіки за областями.
            • Yasno, ЦЕК, alerts.energy — додаткові джерела графіків.
            """
        )
        section(
            "Приватність",
            """
            Застосунок не створює акаунтів і не збирає персональних даних. \
            Локальний сервер слухає лише адресу 127.0.0.1. Налаштування \
            («Моя черга», тема, сповіщення) зберігаються тільки на цьому Mac.
            """
        )
        section(
            "Дані та логи",
            """
            Тека даних: \(dataDirectory)
            Лог застосунку: app.log
            Лог сервера: server.log
            Веб-дашборд: http://127.0.0.1:\(AppState.shared.port)/dashboard.html
            """
        )
        section(
            "Системні вимоги",
            """
            macOS 13 або новіша, Python 3.10+. Python використовується локально \
            для сервера. При першому запуску може знадобитися час на встановлення \
            залежностей.
            """
        )
        section(
            "Правовласники",
            """
            Дані належать відповідним джерелам і використовуються як є. \
            Застосунок неофіційний, не пов’язаний з постачальниками \
            електроенергії та надається без гарантій.
            """
        )
    }

    // MARK: Довідка

    @ViewBuilder
    private var helpBody: some View {
        section(
            "Запуск",
            """
            Відкрийте «Без світла». При першому запуску застосунок запускає \
            локальний сервер і може встановлювати Python-залежності — це триває \
            кілька хвилин. Коли з’явиться графік, усе готово.
            """
        )
        section(
            "Вибір області",
            """
            У розділі «Область» виберіть потрібну область або місто. Якщо поруч \
            є позначка «(немає графіка)», графік для цієї області ще не \
            опубліковано постачальником.
            """
        )
        section(
            "Графік по чергах",
            """
            Для кожної черги показано години без світла та години зі світлом. \
            Поточний відрізок підсвічується, щоб було видно стан просто зараз.
            """
        )
        section(
            "«Моя черга»",
            """
            Натисніть зірочку на потрібній черзі. Після цього застосунок рахує \
            стан світла саме для неї та надсилає сповіщення про зміни — навіть \
            коли вікно закрито.
            """
        )
        section(
            "Сповіщення",
            """
            Сповіщення macOS можна увімкнути або вимкнути в меню іконки в \
            меню-барі (пункт «Сповіщення»). Якщо macOS заблокував сповіщення, \
            скористайтеся пунктом «Дозволити сповіщення в macOS…».
            """
        )
        section(
            "JSON для Google Home / Calendar",
            """
            Натисніть кнопку «{}» — відкриється вікно експорту. Виберіть \
            «Сьогодні», «Завтра» або «Обидва», потім «Копіювати» чи \
            «Поділитися». Якщо графік області ще не опубліковано, буде \
            скопійовано заглушку: 12 черг (1.1–6.2) з порожніми днями 0–6 — \
            так пристрої в Google Home залишаються на місці.
            """
        )
        section(
            "Аварійні відключення",
            """
            Застосунок показує аварійні відключення й надсилає про них \
            сповіщення. Дані оновлюються автоматично.
            """
        )
        section(
            "Меню-бар",
            """
            Біля іконки в меню-барі видно короткий статус: час наступного \
            відключення або повернення світла, а за аварійних відключень — їхню \
            кількість. Лівий клік відкриває віджет із деталями за вашою чергою \
            (години відключень сьогодні й завтра), правий клік — меню: \
            «Відкрити застосунок», «Сховати в трею», «Оновити дані», \
            «Сповіщення» та «Вийти».
            """
        )
        section(
            "Гарячі клавіші",
            """
            • ⌘R — оновити дані.
            • ⌘Q — вийти із застосунку.
            • ⌘⇧/ — відкрити цю довідку.
            """
        )
        section(
            "Якщо щось не працює",
            """
            Перевірте лог сервера server.log у теці даних. Якщо графіки не \
            оновлюються, скористайтеся пунктом «Оновити дані» або перезапустіть \
            застосунок. Для повного скидання видаліть теку даних — при \
            наступному запуску вона створиться заново.
            """
        )
    }

    // MARK: Спільне

    private func section(_ title: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.headline)
            Text(text)
                .font(.body)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        }
    }

    private var footer: some View {
        HStack(spacing: 10) {
            Button("Відкрити дашборд у браузері") {
                if let url = URL(string: "http://localhost:\(AppState.shared.port)/dashboard.html") {
                    NSWorkspace.shared.open(url)
                }
            }
            Button("Показати теку даних") {
                NSWorkspace.shared.activateFileViewerSelecting([ViewModel.dataDirectory])
            }
            Spacer(minLength: 0)
            Button("Закрити") {
                NSApp.keyWindow?.close()
            }
        }
        .controlSize(.regular)
    }
}

// MARK: - App
#if !AGENT_MODE
@main
struct BezSvitlaApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @ObservedObject private var vm = AppState.shared.vm

    var body: some Scene {
        Window("Без світла", id: "main") {
            MainWindow(vm: vm)
        }
        .windowStyle(.hiddenTitleBar)
        .windowToolbarStyle(.unifiedCompact)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Оновити") { NotificationCenter.default.post(name: .refresh, object: nil) }
                    .keyboardShortcut("r")
            }
            CommandGroup(replacing: .appInfo) {
                Button("Про «Без світла»") { InfoWindowController.shared.show(.about) }
            }
            CommandGroup(replacing: .help) {
                Button("Довідка «Без світла»") { InfoWindowController.shared.show(.help) }
                    .keyboardShortcut("/", modifiers: [.command, .shift])
            }
        }
    }
}
#endif

extension Notification.Name {
    static let refresh = Notification.Name("refresh")
}
