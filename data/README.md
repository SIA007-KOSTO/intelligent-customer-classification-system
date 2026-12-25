# UN Comtrade aggregate trade data — source note

## Source

- **Database:** UN Comtrade Database, public preview API (no API key used).
- **Endpoint base:** `https://comtradeapi.un.org/public/v1/preview/C/A/HS`
- **Date accessed:** 2026-12-19
- **Type / frequency / classification path:** `C` (commodities) / `A` (annual) / `HS`
- **Value field used:** `primaryValue`, in current US dollars as returned by the API. In the returned records, imports (`flowCode=M`) carry a `cifvalue` and exports (`flowCode=X`) carry a `fobvalue`; `primaryValue` equals the CIF value for imports and the FOB value for exports in these records.
- **Common parameters:** `flowCode=M,X`, `partner2Code=0`, `motCode=0`, `customsCode=C00`, `maxRecords=500`. One probe request (Bangladesh reporter, China partner, 2023) omitted the `partner2Code`/`motCode`/`customsCode` filters; it also returned no records (see `fetch_log.json`).
- **Reporter / partner codes:** China 156, Bangladesh 50, India 699, Pakistan 586, United Arab Emirates 784, Saudi Arabia 682, Nepal 524, Sri Lanka 144, Viet Nam 704.
- **Commodity codes:** `TOTAL` for all-commodity bilateral totals; HS chapters (2-digit) `39, 52, 54, 61, 62, 84, 85` for China–Bangladesh chapter detail.
- **Years tried:** 2024 first, then 2023, then 2022 where 2024 returned no records.
- **Requests:** 15 logged requests saved in `fetch_log.json` (plus one initial connectivity test of the China–Bangladesh 2024 TOTAL query, not saved separately). All logged requests returned HTTP 200; no HTTP 429 rate-limit response was received. Requests were spaced by about 1.2 seconds.
- **Raw responses:** verbatim JSON bodies in `raw/`, one file per logged request, including empty (`count: 0`) responses. `summary.csv` is the flow-level extraction of every non-empty record; `bilateral_totals.csv` adds the derived exports+imports sum and exports−imports balance (arithmetic on the API values, labelled `derived` in the column names). No values were estimated or rounded in the CSVs.

## What succeeded

- **China as reporter, 2024, TOTAL:** complete — imports and exports for all eight partners (Bangladesh, India, Pakistan, United Arab Emirates, Saudi Arabia, Nepal, Sri Lanka, Viet Nam), 16 records in one request.
- **China as reporter, Bangladesh as partner, 2024, HS chapters 39/52/54/61/62/84/85:** complete — imports and exports for all seven chapters, 14 records.
- **Bangladesh as reporter:** **no records returned** (`count: 0`, HTTP 200, empty `error`) for partners China/India/Pakistan in 2024, and for each partner separately in 2023 and 2022, for both `TOTAL` and the HS-chapter query (China partner), including the probe without customs/mode-of-transport filters. This is reported as an absence in the preview API response, not as zero trade.
- **Mirror reporters for Bangladesh bilateral totals, 2024, TOTAL:** India as reporter with Bangladesh as partner (2 records) and Pakistan as reporter with Bangladesh as partner (2 records) succeeded, so Bangladesh's bilateral totals with China, India and Pakistan are all available for 2024 from the partner country's reporting (China-reported for China–Bangladesh, India-reported for India–Bangladesh, Pakistan-reported for Pakistan–Bangladesh).

## Bilateral totals, TOTAL, 2024 (exact API values, USD)

| Reporter | Partner | Flow | Year | Value (USD) |
|---|---|---|---:|---:|
| China (156) | Bangladesh (50) | Imports (M) | 2024 | 1,166,664,753 |
| China (156) | Bangladesh (50) | Exports (X) | 2024 | 22,882,074,500 |
| China (156) | Sri Lanka (144) | Imports (M) | 2024 | 391,804,830 |
| China (156) | Sri Lanka (144) | Exports (X) | 2024 | 4,968,694,576 |
| China (156) | Nepal (524) | Imports (M) | 2024 | 37,109,333 |
| China (156) | Nepal (524) | Exports (X) | 2024 | 2,159,980,736 |
| China (156) | Pakistan (586) | Imports (M) | 2024 | 2,815,285,918 |
| China (156) | Pakistan (586) | Exports (X) | 2024 | 20,227,896,062 |
| China (156) | Saudi Arabia (682) | Imports (M) | 2024 | 57,527,490,444 |
| China (156) | Saudi Arabia (682) | Exports (X) | 2024 | 50,045,321,813 |
| China (156) | India (699) | Imports (M) | 2024 | 17,998,906,339 |
| China (156) | India (699) | Exports (X) | 2024 | 120,463,271,143 |
| China (156) | Viet Nam (704) | Imports (M) | 2024 | 98,691,796,812 |
| China (156) | Viet Nam (704) | Exports (X) | 2024 | 161,851,260,645 |
| China (156) | United Arab Emirates (784) | Imports (M) | 2024 | 36,283,297,817 |
| China (156) | United Arab Emirates (784) | Exports (X) | 2024 | 65,592,681,317 |
| India (699) | Bangladesh (50) | Imports (M) | 2024 | 1,861,918,144.156 |
| India (699) | Bangladesh (50) | Exports (X) | 2024 | 11,317,821,377.763 |
| Pakistan (586) | Bangladesh (50) | Imports (M) | 2024 | 46,009,490.771 |
| Pakistan (586) | Bangladesh (50) | Exports (X) | 2024 | 778,114,978.317 |

Derived bilateral total (imports + exports, arithmetic sum of the two API values above):

| Reporter | Partner | Year | Imports (USD) | Exports (USD) | Bilateral total M+X (USD, derived) |
|---|---|---:|---:|---:|---:|
| China (156) | Bangladesh (50) | 2024 | 1,166,664,753 | 22,882,074,500 | 24,048,739,253 |
| China (156) | Sri Lanka (144) | 2024 | 391,804,830 | 4,968,694,576 | 5,360,499,406 |
| China (156) | Nepal (524) | 2024 | 37,109,333 | 2,159,980,736 | 2,197,090,069 |
| China (156) | Pakistan (586) | 2024 | 2,815,285,918 | 20,227,896,062 | 23,043,181,980 |
| China (156) | Saudi Arabia (682) | 2024 | 57,527,490,444 | 50,045,321,813 | 107,572,812,257 |
| China (156) | India (699) | 2024 | 17,998,906,339 | 120,463,271,143 | 138,462,177,482 |
| China (156) | Viet Nam (704) | 2024 | 98,691,796,812 | 161,851,260,645 | 260,543,057,457 |
| China (156) | United Arab Emirates (784) | 2024 | 36,283,297,817 | 65,592,681,317 | 101,875,979,134 |
| Pakistan (586) | Bangladesh (50) | 2024 | 46,009,490.771 | 778,114,978.317 | 824,124,469.088 |
| India (699) | Bangladesh (50) | 2024 | 1,861,918,144.156 | 11,317,821,377.763 | 13,179,739,521.919 |

## China–Bangladesh HS chapters, China as reporter, 2024 (exact API values, USD)

| Reporter | Partner | HS chapter | Commodity (short label) | Flow | Year | Value (USD) |
|---|---|---|---|---|---:|---:|
| China (156) | Bangladesh (50) | 39 | Plastics and articles thereof | Imports (M) | 2024 | 18,309,744 |
| China (156) | Bangladesh (50) | 39 | Plastics and articles thereof | Exports (X) | 2024 | 1,138,679,590 |
| China (156) | Bangladesh (50) | 52 | Cotton | Imports (M) | 2024 | 79,673,687 |
| China (156) | Bangladesh (50) | 52 | Cotton | Exports (X) | 2024 | 2,278,230,068 |
| China (156) | Bangladesh (50) | 54 | Man-made filaments | Imports (M) | 2024 | 101,809 |
| China (156) | Bangladesh (50) | 54 | Man-made filaments | Exports (X) | 2024 | 1,503,934,531 |
| China (156) | Bangladesh (50) | 61 | Articles of apparel and clothing accessories, knitted or crocheted | Imports (M) | 2024 | 188,921,856 |
| China (156) | Bangladesh (50) | 61 | Articles of apparel and clothing accessories, knitted or crocheted | Exports (X) | 2024 | 55,534,675 |
| China (156) | Bangladesh (50) | 62 | Articles of apparel and clothing accessories, not knitted or crocheted | Imports (M) | 2024 | 262,264,245 |
| China (156) | Bangladesh (50) | 62 | Articles of apparel and clothing accessories, not knitted or crocheted | Exports (X) | 2024 | 102,802,477 |
| China (156) | Bangladesh (50) | 84 | Nuclear reactors, boilers, machinery and mechanical appliances; parts thereof | Imports (M) | 2024 | 1,503,211 |
| China (156) | Bangladesh (50) | 84 | Nuclear reactors, boilers, machinery and mechanical appliances; parts thereof | Exports (X) | 2024 | 2,215,937,676 |
| China (156) | Bangladesh (50) | 85 | Electrical machinery and equipment and parts thereof | Imports (M) | 2024 | 3,633,872 |
| China (156) | Bangladesh (50) | 85 | Electrical machinery and equipment and parts thereof | Exports (X) | 2024 | 2,307,911,155 |

## Caveats for thesis use

1. **Aggregate data only.** UN Comtrade publishes country-to-country aggregate merchandise trade statistics. **Customer-level customs records are not public**: these data cannot identify individual importing/exporting firms or customers, their order histories, or their RFM values. Any customer-level records used to demonstrate the classification/management system must therefore be described as sample/illustrative data, with the Comtrade figures used only as real aggregate market context (market size, partner ranking, commodity structure).
2. **Mirror statistics.** Because Bangladesh-reported records were not returned by the preview API for 2022–2024, Bangladesh bilateral figures here are partner-reported (mirror) statistics. Mirror and reporter figures for the same bilateral flow commonly differ because of CIF/FOB valuation, partner attribution, coverage, timing, and re-exports/re-imports; do not present mirror values as Bangladesh's own reported statistics, and always name the reporter.
3. **Valuation.** Imports are on a CIF basis and exports on an FOB basis in the returned records, so imports+exports and export−import balances mix valuation bases, as is conventional in Comtrade-based bilateral totals.
4. **Preview API records as returned.** Returned records show `classificationCode=H6`, `isAggregate=true`, `isReported=false`, and `legacyEstimationFlag=4`. Values are reproduced exactly as returned (including decimal values for India- and Pakistan-reported records); if the thesis needs to discuss estimation/aggregation flags, check the current UN Comtrade documentation for their definitions before interpreting them.
5. **Empty response ≠ zero trade.** `count: 0` for Bangladesh as reporter means no records were returned for those parameters in the public preview API on the access date; it must not be cited as evidence of no trade.
6. **Reproducibility.** Exact request URLs are in `fetch_log.json`; verbatim responses are in `raw/`. Re-running the same URLs later may return revised figures as countries revise their submissions.

## Suggested citation

> United Nations Statistics Division, UN Comtrade Database (public preview API), annual commodity trade (HS), reporter/partner/flow/commodity parameters as documented in `fetch_log.json`, accessed 2026-12-19. Values are `primaryValue` in current US dollars; imports CIF, exports FOB. Bangladesh bilateral figures are partner-reported (mirror) statistics because Bangladesh-reported records were not returned for 2022–2024.

## Files

- `summary.csv` — every non-empty record extracted (reporter, partner, year, flow, commodity, exact USD value, CIF/FOB, flags, raw source file).
- `bilateral_totals.csv` — TOTAL imports, exports, derived M+X bilateral total and derived X−M balance per reporter–partner, 2024.
- `fetch_log.json` — every logged request: label, exact URL, HTTP status, record count, error field.
- `raw/*.json` — verbatim API response bodies, including empty responses.
- `README.md` — this source note.
