%dw 2.0
input payload: {checkIn: Date, checkOut: Date} application/json
// Inputs where this is false are skipped: a stay ends after it starts.
var assume = (payload.checkIn as Date) < (payload.checkOut as Date)
---
(out: {nights: Number}) -> {
  "at least one night": out.nights >= 1,
  "nights are the days between": out.nights == daysBetween(payload.checkIn as Date, payload.checkOut as Date)
}
