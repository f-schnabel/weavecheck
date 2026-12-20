%dw 2.0
output application/json
---
(payload map (if ($.active) $.name else null)) filter ($ != null)