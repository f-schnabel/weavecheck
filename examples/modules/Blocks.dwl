%dw 2.0
// Intersection types, as in Slack's Block Kit: a section has either a text or fields.
type WithId = {id?: String}
type Text = WithId & {"type": "plain_text" | "mrkdwn", text: String}
type Section = (WithId & {text: Text} | WithId & {fields: Array<Text>}) & {"type": "section"}

fun texts(section: Section) = section match {
  case s if (s.fields?) -> s.fields map $.text
  else -> [section.text.text]
}

// Bug: a section with fields has no text.
fun label(section: Section) = section.text.text ++ ""

// Every generated argument is a Section to DataWeave, too.
fun checked(section: Section) = if (section is Section) section else dw::Runtime::fail("not a Section")

// Optional-only part first: DataWeave mischecks objects built with `{(...)}` or `mapObject` against this order.
fun focus(button: {focus?: Boolean} & {"type": "button"}) = button
