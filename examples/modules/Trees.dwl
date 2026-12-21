%dw 2.0
import Tree from Calendar

// Overloads whose declared types are imported from another module.
fun count(tree: Tree): Number = 1 + sum(tree.children map count($))

fun count(trees: Array<Tree>): Number = sum(trees map count($))
