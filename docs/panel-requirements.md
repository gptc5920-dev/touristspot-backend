# Thesis panel requirement checklist

The software supports the following requirements. Actual destination data, prices, inventories, permits, and source confirmation must be supplied by the Tourism Office and business owners. No field visits or external coordination are represented as completed.

| Item | Implemented behavior | Evidence / limitation |
| --- | --- | --- |
| 1 | Discovery, recommendations, routes, and itinerary selection are restricted to Sergio Osmeña Sr., municipality code `0907214000`. | Uncoded records are hidden from public planning and appear in the administrator attention queue for confirmation. |
| 2 | Administrators upload PDF/image soft copies of business permits, business compliance, environmental compliance, and other requirements. | Staff-only list/upload/download/delete API; private database storage. Tourist access is denied. |
| 3 | Available-from/until controls are removed from destination and tourist preference screens. | Legacy database/API fields remain compatible with existing clients. The itinerary retains departure/finish times for scheduling. |
| 4 | Food offerings include minimum/maximum per-meal prices and per-person/group units. | Group meal estimates use listed ranges, meal count, and trip days. Unknown food prices produce an incomplete subtotal. |
| 5 | Entrance fees and nightly room or camping/tent accommodation enter the group estimate. | Unit requirements round up by guest capacity and cannot exceed listed inventory. |
| 6 | Businesses can list food, rooms, camping, transport, and optional activity/service offerings. | Admin records the information source and confirmation date. Real owner interviews and price collection remain fieldwork. |
| 7 | Explicit Day trip and Overnight stay controls, days/nights, stay type, activity choices, and transportation choices. | Hiking, Walking, Guided tour, Camping, Swimming, Photography, Local dining, Sightseeing, and Bird watching match listed activities or services. |
| 8 | Trip amounts are labeled estimated budgets; missing prices produce estimated subtotals. | These are estimates, not bookings, quotations, or guaranteed prices. |
| 9 | Separate adult, child, and senior citizen counts total the travel group. | Server validation rejects inconsistent totals and invalid counts. Entrance fees apply to every guest unless a supported rate is recorded; no age discounts are invented. |
| 10 | Source/confirmation fields and tourist preferences, reviews, and private suggestions support the record phase. | Contacting the Tourism Office/business owners and collecting first-hand requirements are not automatically performed by the application. |
| 11 | Only the Best Match recommendation badge is shown, at a 70% preference-match threshold. | Highly Recommended and popularity tiers are absent. Other eligible results have no recommendation badge. |
| 12 | A Previously visited tab lists each tourist's confirmed past destinations and dates. | Traveler-owned GET/POST/DELETE endpoints; no other tourist can read or delete another account's history. Saved plans are not treated as visits. |
| 13 | Rating averages and the tourist's own rating influence the score; review count does not add a ranking bonus. | Cards show estimated visit amounts and explain which costs they cover. |
| 14 | Interests, tourism categories, activities, estimated budget, travel style, and other personal preferences guide recommendations. | Best Match only is optional. Known total costs above the requested group budget cause itinerary generation to reject the plan. Missing costs remain explicitly unknown. |
| 15 | Transfers use the selected walking, public transit, motorcycle, or private vehicle mode. | Schedule estimates use coordinates and mode speeds; missing starting pins use a disclosed rough fallback. Road maps are a separate on-demand estimate, without live traffic. |
| 16 | Every itinerary day and stop has its calendar date; visits have duration and estimated arrival/departure times. | A three-day plan uses three consecutive dates. Day tabs show each day; PDFs and print views include all days. A day with no fitting additional destination is explicitly left free. |
| 17 | Transfers and visits display their times; accommodation displays check-in and final check-out dates/times. | Confirm business operating/check-in rules directly before traveling. |
| 18 | Private vehicle/motorcycle fuel expenses use supplied fuel price, efficiency, vehicle count, and estimated distance. | Distances are straight-line estimates; road travel may cost more. Public transit uses listed transfer rates or a traveler-entered group allowance. |
| 19 | The budget combines all known entrance, food, lodging, selected service, and transport costs. | Lodging breakdowns show required rooms/tents, guests per unit, available unit counts, and estimated costs in the screen and PDF. Inventories are estimates, not reservations. |

## Verification

- `itineraries/test_panel_recommendations.py`: local scope, group pricing, lodging/tent capacity, food, fuel, transport, age counts, private permits, scheduling boundaries, and rating-count independence.
- `itineraries/test_visits_and_activities.py`: visit ownership, actual/past dates, updates/removal, inactive history, activity matching, saved-plan separation, and recommendation fallback filtering.
- Frontend `activityPreferences.test.js`: activity aliases and business-supplied evidence; existing request, availability, route, and display tests remain in place.
- Headless browser checks exercise administrator uploads, activity/trip choices, private visit-history controls, mobile layout, printing, and PDF dates/costs with isolated API fixtures.
