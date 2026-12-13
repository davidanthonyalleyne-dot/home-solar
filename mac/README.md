# Solar for the Mac

A SwiftUI app for macOS 12 (Monterey) and later, Intel and Apple silicon. It opens the same encrypted
`data.json` as the iPhone, iPad and Apple TV apps with the same passphrase (typed once, kept in the Mac's
keychain) and compiles their model code straight from `../ios` (`SolarDB.swift`, `NowModel.swift`,
`Status.swift`, `WidgetData.swift`), so the numbers and rules are the same.

- `Solar/MacShims.swift`: the two things the shared code needs that macOS lacks (a light/dark colour type and the sounds).
- `Solar/SolarMacApp.swift`: the window, sidebar, unlock screen, Settings and the screenshot mode.
- `Solar/MacNow.swift`, `MacMonth.swift`, `MacHistory.swift`, `MacCharts.swift`: the screens.

It keeps to what macOS 12 has: no Swift Charts, no NavigationStack, no `Task.sleep(for:)`.
The build (`.github/workflows/mac-build.yml`) compiles both architectures, runs the app on the bundled
sample numbers and saves a picture of each screen (`macshots`), then packages `Solar-for-Mac.zip`.

Not in this first build: Ask Sunny, uploads, the full Settings pages, alerts, the menu bar item and widgets.
