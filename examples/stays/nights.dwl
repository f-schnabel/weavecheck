%dw 2.0
import between from dw::core::Periods
input payload application/json
output application/json
---
// Bug: `.days` is only the days part of the period (P1M3D: 3), not the days between.
{nights: between(payload.checkOut as Date, payload.checkIn as Date).days}
