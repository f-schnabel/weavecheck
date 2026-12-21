%dw 2.0
// Type parameters are generated as their upper bound (`T <: Number`: numbers), else as any value.

fun first<T>(items: Array<T>): T | Null = items[0]

fun larger<T <: Number>(a: T, b: T): T = if (a > b) a else b

fun describe(value: Any): String = typeOf(value) as String

// 4 parameters: `dw::core::Types::functionParamTypes` throws on these (DataWeave 2.9-2.13), so the declared types are used.
fun between(value: Number, low: Number, high: Number, inclusive: Boolean): Boolean =
  if (inclusive) value >= low and value <= high else value > low and value < high

// Overloads: one target each.
fun size(text: String): Number = sizeOf(text)
fun size(nothing: Null): Number = 0
