%dw 2.0
type Entry = {title: String}
// `entry*`: the key repeats; `@(id: Number)`: an attribute
input payload: {feed: {entry @(id: Number)*: Entry}} application/xml
output application/json
---
(rows: Array<{id: Number, title: String}>) -> {
    "one row per entry": sizeOf(rows) == sizeOf(payload.feed.*entry)
}
