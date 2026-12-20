%dw 2.0
import slug from Strings
input s: String application/json
output application/json
---
() -> {
    "idempotent": slug(slug(s)) == slug(s),
    "no leading dash": not (slug(s) startsWith "-")
}