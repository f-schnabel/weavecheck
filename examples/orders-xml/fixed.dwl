%dw 2.0
output application/json
---
(payload.orders.*order default []) map {
    id: $.id as Number,
    customer: $.customer default ""
}