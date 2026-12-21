%dw 2.0
// Type metadata with JSON Schema keywords restricts generated arguments and is checked on results.
// DataWeave itself ignores it in calls.
type Cents = Number {minimum: 0, multipleOf: 1}
type Currency = String {pattern: "^[A-Z]{3}\$"}
type Percent = Number {minimum: 0, maximum: 100}
type People = Number {minimum: 1, maximum: 50, multipleOf: 1}

// Without `minimum: 1` on People, weavecheck would find the division by zero.
fun share(amount: Cents, people: People): Cents = floor(amount / people)

fun label(amount: Cents, currency: Currency): String = "$(lower(currency)) $(amount)"

// Bug: 1% off 1 cent leaves 0.99 cents; Cents are whole.
fun discount(amount: Cents, percent: Percent): Cents = amount - amount * percent / 100
