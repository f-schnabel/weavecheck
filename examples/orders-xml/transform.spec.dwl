// Orders from an XML API, mapped to JSON. Passes hand-written tests with two orders.
%dw 2.0
import * from types::Orders
input payload: OrdersXml application/xml  // weavecheck generates this XML input
---
(rows: OrderRows) -> {                    // rows is the output of transform.dwl
    "one row per order": sizeOf(rows) == sizeOf(payload.orders.*order default []),
    "ids kept": (rows map $.id) == ((payload.orders.*order default []) map ($.id as Number))
}
