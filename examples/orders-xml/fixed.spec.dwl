%dw 2.0
import * from types::Orders
input payload: OrdersXml application/xml
output application/json
---
(rows: OrderRows) -> {
    "one row per order": sizeOf(rows) == sizeOf(payload.orders.*order default []),
    "ids kept": (rows map $.id) == ((payload.orders.*order default []) map ($.id as Number))
}