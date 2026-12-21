%dw 2.0
output application/json
---
payload.feed.*entry map {id: $.@id as Number, title: $.title}
