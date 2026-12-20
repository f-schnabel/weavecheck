// A "harmless" refactor: run with --against old.dwl
%dw 2.0
input payload: Array<{name: String | Null, active: Boolean}> application/json
output application/json
---
(names: Array<String | Null>, old) -> {
    "same as old": names == old
}