%dw 2.0

fun slug(s: String): String = lower(s) replace /[^a-z0-9]+/ with "-"

fun firstWord(s: String): String = (s splitBy " ")[0]

fun percent(part: Number, total: Number): Number = part / total * 100

fun shout(s) = upper(s) ++ "!"