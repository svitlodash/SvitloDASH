import XCTest

final class SvitloDashUITests: XCTestCase {
    override func setUpWithError() throws {
        continueAfterFailure = false
    }

    func testApplicationBootsAndShowsMainTabs() throws {
        let app = XCUIApplication()
        app.launch()

        XCTAssertTrue(
            app.tabBars.firstMatch.waitForExistence(timeout: 30),
            "Головні вкладки не з'явились після завершення запуску"
        )
        XCTAssertTrue(app.navigationBars["Головна"].waitForExistence(timeout: 5))
        XCTAssertTrue(
            app.staticTexts["Архівний знімок"].waitForExistence(timeout: 5),
            "Архівний знімок має бути чесно позначений на головному екрані"
        )

        app.buttons["Налаштування"].tap()
        XCTAssertTrue(app.navigationBars["Налаштування"].waitForExistence(timeout: 5))
        app.navigationBars["Налаштування"].buttons.firstMatch.tap()

        let tabs = ["Головна", "Графік", "Дані", "Діагностика"]
        for tab in tabs {
            XCTAssertTrue(
                app.buttons[tab].exists || app.tabBars.buttons[tab].exists,
                "Вкладку \(tab) не знайдено"
            )
        }

        app.tabBars.buttons["Графік"].tap()
        XCTAssertTrue(app.navigationBars["Графік"].waitForExistence(timeout: 5))

        app.tabBars.buttons["Діагностика"].tap()
        XCTAssertTrue(app.navigationBars["Діагностика"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Перевірки"].waitForExistence(timeout: 5))
    }
}
