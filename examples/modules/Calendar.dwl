%dw 2.0
type Tree = {size: Number, children: Array<Tree>}

// Fails for periods with a time part: a Date has no hours, minutes or seconds to add.
fun due(start: Date, term: Period): Date = start + term

fun totalSize(tree: Tree): Number = tree.size + sum(tree.children map totalSize($))

fun inZone(at: DateTime, zone: TimeZone): DateTime = at >> zone
