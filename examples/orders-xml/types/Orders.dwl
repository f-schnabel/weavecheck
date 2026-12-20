%dw 2.0
type Order = {id: Number, customer: String, note?: String}
type OrdersXml = {orders: {order: Array<Order>}}
type OrderRows = Array<{id: Number, customer: String}>