%dw 2.0
// Type parameters are generated as their upper bound (`T <: Number`: numbers), else as any value.

fun first<T>(items: Array<T>): T | Null = items[0]

fun larger<T <: Number>(a: T, b: T): T = if (a > b) a else b

fun describe(value: Any): String = typeOf(value) as String
