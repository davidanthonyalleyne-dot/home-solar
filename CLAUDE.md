
## Diagnostics
The app sends problems (errors, ignored tab taps, taps something else caught on the tab bar) to `data/diag/*.json`, with recent steps and screen details and no energy or personal data. When David reports a bug, `git pull` and read the newest files there first.

## The web app is frozen
On December 8, 2026 David asked to stop updating the web app. New features and fixes go to the iPhone, iPad and Apple TV apps only (`ios/`). Leave `web/app.js`, `web/style.css`, `web/lock.js` and `web/index.html` as they are unless he asks, or a change to the data format would break the page. Everything else keeps running: the hourly build (`scripts/`), the encrypted data on Pages, which the apps read, and `web/callback.html`, the page SolarEdge returns to after signing in. The overview's app version is the iPhone app's.
