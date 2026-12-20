%dw 2.0
output application/json
---
payload.orders.order map {
    id: $.id as Number,
    customer: $.customer
}