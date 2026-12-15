import Foundation
import CryptoKit

enum DigestHelper {
    /// SHA-256 локального набору даних. Використовується для цілісності
    /// імпорту/експорту — без ключів, без мережі.
    static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data)
            .map { String(format: "%02x", $0) }
            .joined()
    }
}
