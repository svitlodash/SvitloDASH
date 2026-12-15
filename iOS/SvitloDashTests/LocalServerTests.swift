import XCTest
@testable import SvitloDash

@MainActor
final class LocalServerTests: XCTestCase {
    func testServerStartsOnLoopbackAndAnswersHealthRequest() async throws {
        let server = LocalHTTPServer()
        let port = try await server.start(
            handler: { request in
                .json([
                    "path": request.path,
                    "method": request.method,
                    "loopbackOnly": true
                ])
            },
            onRequest: {},
            onEvent: { _ in }
        )
        defer { server.stop() }

        XCTAssertGreaterThan(port, 0)

        let client = LoopbackClient()
        let probe = await client.probe(port: port)
        XCTAssertTrue(probe.isHealthy, probe.error ?? "")
        XCTAssertEqual(probe.statusCode, 200)

        let (status, data) = try await client.send(
            port: port, path: "/api/regions?region=kyiv", method: "GET"
        )
        XCTAssertEqual(status, 200)
        let object = try XCTUnwrap(
            JSONSerialization.jsonObject(with: data) as? [String: Any]
        )
        XCTAssertEqual(object["path"] as? String, "/api/regions")
        XCTAssertEqual(object["method"] as? String, "GET")
        XCTAssertEqual(object["loopbackOnly"] as? Bool, true)
    }

    func testDoubleStartIsRejected() async throws {
        let server = LocalHTTPServer()
        _ = try await server.start(
            handler: { _ in .json(["ok": true]) },
            onRequest: {},
            onEvent: { _ in }
        )
        defer { server.stop() }

        do {
            _ = try await server.start(
                handler: { _ in .json(["ok": true]) },
                onRequest: {},
                onEvent: { _ in }
            )
            XCTFail("Другий запуск мав бути відхилений")
        } catch {
            XCTAssertEqual(error.localizedDescription, LocalServerError.alreadyRunning.errorDescription)
        }
    }

    func testPostBodyIsPassedToHandler() async throws {
        let server = LocalHTTPServer()
        let port = try await server.start(
            handler: { request in
                .json([
                    "bytes": request.body.count,
                    "text": String(data: request.body, encoding: .utf8) ?? ""
                ])
            },
            onRequest: {},
            onEvent: { _ in }
        )
        defer { server.stop() }

        let body = Data("{\"datasets\":[]}".utf8)
        let client = LoopbackClient()
        let warmup = await client.probe(port: port)
        XCTAssertTrue(warmup.isHealthy, warmup.error ?? "")
        let (status, data) = try await client.send(
            port: port, path: "/api/import", method: "POST", body: body
        )
        XCTAssertEqual(status, 200)
        let object = try XCTUnwrap(
            JSONSerialization.jsonObject(with: data) as? [String: Any]
        )
        XCTAssertEqual(object["bytes"] as? Int, body.count)
        XCTAssertEqual(object["text"] as? String, "{\"datasets\":[]}")
    }
}
