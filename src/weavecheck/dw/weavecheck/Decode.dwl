/**
 * Decodes function arguments weavecheck binds as tagged JSON (`values.to_json(..., tagged=True)`).
 */
%dw 2.0

fun weavecheckDecode(v: Any): Any = v match {
  case a is Array -> a map weavecheckDecode($)
  case o is Object -> o."\$wc" match {
    // not `{(pairs)}`: DataWeave 2.13 mischecks such objects against `{c?: T} & {a: U}` (order-dependent)
    case "Obj" -> o.pairs reduce ((p, acc = {}) -> acc ++ {(p.k) @((weavecheckDecode(p.a))): weavecheckDecode(p.v)})
    case "Date" -> o.v as Date
    case "DateTime" -> o.v as DateTime
    case "LocalDateTime" -> o.v as LocalDateTime
    case "Time" -> o.v as Time
    case "LocalTime" -> o.v as LocalTime
    case "Period" -> o.v as Period
    case "TimeZone" -> o.v as TimeZone
    case "Binary" -> o.v as Binary {base: "64"}
    case "Range" -> o."from" to o."to"
    else -> o
  }
  else -> v
}
