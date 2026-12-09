# CSUF Campus Parking — API integration contribution

Scope: JavaScript parking availability, polling, status updates and error handling. No changes to teammates' authentication, navigation, design or detail pages.

## Run the demo
Extract the ZIP and open demo.html in a browser. It uses simulated data only; no network requests are made. No installation required.

## Live browser test
Install Node.js 18 or later. Extract all files, double-click Start-Parking.cmd, keep its window open, and visit http://localhost:8080/live.html. Do not open live.html directly from disk. The local Node server fetches the official API and shares a 60-second cache across clients. No npm packages are needed. If data is unavailable, check the server window for upstream errors.

Verified IDs from the supplied API screenshot: 1 Nutwood Structure, 2 State College Structure, 3 Eastside North, 4 Eastside South, 5 S8 and S10, 6 Fullerton Free Church. The church reports Open rather than a count; show the status and unknown available count. Closed is also supported. Source timestamps are displayed as supplied when a data-parking-updated element exists.

## Integrate into the group website
1. Copy parking.js and parking-config.js into the existing website. Do not replace existing HTML or CSS.
2. The frontend uses /api/parking. Integrate the server.js parking route into the group backend or deploy an equivalent same-origin route with a shared cache. The included server is a local test server, not a replacement for the group backend.
3. Add the following attributes to existing structure cards, replacing EXAMPLE_ID with the actual LotID from the API. Keep existing classes, links and styling.

```html
<article data-parking-lot="EXAMPLE_ID">
  <span data-parking-available>—</span> / <span data-parking-total>—</span>
  <span data-parking-status>Loading</span>
</article>
<p data-parking-message role="status"></p>
<script src="parking-config.js"></script>
<script src="parking.js"></script>
<script src="parking-init.js"></script>
```

Copy parking-init.js alongside the other scripts. Include scripts once, after the cards. The module sets data-parking-state to available, almost-full, full or unavailable; the design teammate can style these selectors. Start only one instance per page. The included server shares a cache across clients in one process. Deploy a single shared upstream cache for the group website; separate server instances do not share this cache.

## Behavior and assumptions
- Expected JSON: array of records (or data/Data array) with LotID, LevelID, Available, TotalSpots, optionally Name and Last_Updated. Only LevelID 0 is used for totals. Schema and IDs confirmed from the supplied API screenshot.
- Full: zero spaces; Almost Full: positive availability at or below 10%; Available: above 10%. Threshold is a proposed design choice, not a school rule.
- Fetch immediately and then no more frequently than every 60 seconds per instance; no overlapping requests. 15-second timeout. Errors and missing records clear displayed counts rather than presenting stale values as live. No demo fallback in live mode.
- The displayed last checked time is local retrieval time, not the source timestamp.

## Verification
Run `node test.js` using Node.js 18+ (only needed for automated tests). Tests passed for normalization, floor exclusion, invalid counts, status boundaries, demo rendering, missing configuration, mocked HTTP success and failure. Direct browser fetch was blocked by CORS on the user computer. The new same-origin server was tested with mocked upstream responses using node test-server.js. Actual upstream connectivity through Node and group integration remain unverified. Before deployment, map actual IDs, serve the group site over HTTP(S), check counts against the official feed, and use browser DevTools Network to verify request spacing and error behavior. The package is ready to share as an integration contribution, not a verified live deployment.
