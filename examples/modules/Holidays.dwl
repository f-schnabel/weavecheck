%dw 2.0
// Easter Sunday (Gregorian, anonymous algorithm). Bug: `mod` binds looser than `+`, so `1 + x mod 31` is
// `(1 + x) mod 31`: day 0 whenever Easter is March 31 (2002, 2013, 2024, ...). Fix: `1 + (x mod 31)`.
// Found in an open-source holiday-calendar library.
fun easter(day: Date): Date = do {
  var year = day.year
  var a = year mod 19
  var b = floor(year / 100)
  var c = year mod 100
  var h = (19 * a + b - floor(b / 4) - floor((b - floor((b + 8) / 25) + 1) / 3) + 15) mod 30
  var l = (32 + 2 * (b mod 4) + 2 * floor(c / 4) - h - c mod 4) mod 7
  var m = floor((a + 11 * h + 22 * l) / 451)
  var x = h + l - 7 * m + 114
  var month = floor(x / 31)
  var dayOfMonth = 1 + x mod 31
  ---
  "$(year as String {format: "0000"})-$(month as String {format: "00"})-$(dayOfMonth as String {format: "00"})" as Date
}
