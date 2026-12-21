/**
 * Describes DataWeave types as JSON for weavecheck (`types.from_description` reads it).
 */
%dw 2.0
import dw::core::Types

fun weavecheckDescribe(t: Type, seen: Array<String>): Any =
  if (Types::isReferenceType(t) and (seen contains Types::nameOf(t))) {kind: "Ref", name: Types::nameOf(t)}
  else if (Types::isReferenceType(t))
    weavecheckStructure(t, seen << Types::nameOf(t)) ++ {name: Types::nameOf(t)} ++ weavecheckMetadata(t)
  else weavecheckStructure(t, seen) ++ weavecheckMetadata(t)

fun weavecheckMetadata(t: Type): Object = do {
  var metadata = Types::metadataOf(t) default {}
  ---
  if (isEmpty(metadata)) {} else {metadata: metadata}
}

fun weavecheckStructure(t: Type, seen: Array<String>): Any =
  if (sizeOf(seen) > 32) {kind: "Any"}
  else if (Types::isLiteralType(t)) {kind: "Literal", value: Types::literalValueOf(t)}
  else if (Types::isUnionType(t)) {kind: "Union", options: Types::unionItems(t) map weavecheckDescribe($, seen)}
  else if (Types::isIntersectionType(t))
    {kind: "Intersection", options: Types::intersectionItems(t) map weavecheckDescribe($, seen)}
  else if (Types::isArrayType(t)) {kind: "Array", item: weavecheckDescribe(Types::arrayItem(t), seen)}
  else if (Types::isObjectType(t)) {kind: "Object", fields: Types::objectFields(t) map (f) -> {
    key: f.key.name.localName,
    namespace: f.key.name.namespace,
    optional: not f.required,
    repeated: f.repeated,
    attributes: f.key.attributes map (a) -> {
      key: a.name.localName, optional: not a.required, "type": weavecheckDescribe(a.value, seen)},
    "type": weavecheckDescribe(f.value, seen)}}
  else if (Types::isStringType(t)) {kind: "String"}
  else if (Types::isNumberType(t)) {kind: "Number"}
  else if (Types::isBooleanType(t)) {kind: "Boolean"}
  else if (Types::isNullType(t)) {kind: "Null"}
  else if (Types::isDateType(t)) {kind: "Date"}
  else if (Types::isDateTimeType(t)) {kind: "DateTime"}
  else if (Types::isLocalDateTimeType(t)) {kind: "LocalDateTime"}
  else if (Types::isTimeType(t)) {kind: "Time"}
  else if (Types::isLocalTimeType(t)) {kind: "LocalTime"}
  else if (Types::isPeriodType(t)) {kind: "Period"}
  else if (Types::isTimeZoneType(t)) {kind: "TimeZone"}
  else if (Types::isBinaryType(t)) {kind: "Binary"}
  else if (Types::isRangeType(t)) {kind: "Range"}
  else if (Types::isUriType(t)) {kind: "Uri"}
  else if (Types::isKeyType(t)) {kind: "Key"}
  else if (Types::isRegexType(t)) {kind: "Regex"}
  else if (Types::isNamespaceType(t)) {kind: "Namespace"}
  else if (Types::isAnyType(t)) {kind: "Any"}
  else if (Types::isFunctionType(t)) {kind: "Function"}
  else if (Types::isNothingType(t)) {kind: "Nothing"}
  else if (Types::isTypeType(t)) {kind: "Type"}
  else {kind: "type " ++ (Types::nameOf(t) default "parameter")}

fun weavecheckSignature(f: Any): Any = do {
  var t = typeOf(f)
  var returns = Types::functionReturnType(t)
  ---
  if (not Types::isFunctionType(t)) null
  else {
    params: Types::functionParamTypes(t) map (p) -> {
      name: p.name, optional: p.optional, "type": weavecheckDescribe(p.paramType default Any, [])},
    returns: if (returns == null) {kind: "Any"} else weavecheckDescribe(returns, [])
  }
}
