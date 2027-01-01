package com.damirl.ray.audio

import org.json.JSONObject

/** What Ray says for what the model wrote: the same steps as the server's (serve/speech.py) and the web app's. */
object SpeechCleaner {
    private val LINE_END_REGEX = Regex("\\r\\n?")
    private val THINK_REGEX = Regex("(?is)<think>.*?</think>")
    private val THINK_OPEN_REGEX = Regex("(?is)<think>.*$")
    // fenced code, also below an item of a list, and a block whose end is missing.  The lines around it are not part of
    // the match: the next block may start right behind it
    private val CODE_BLOCK_REGEX = Regex("(?m)^```([^\\n`]*)\\n([\\s\\S]*?)^```[ \\t]*$")
    private val CODE_BLOCK_IN_LIST_REGEX = Regex("(?m)^[ \\t]+```([^\\n`]*)\\n([\\s\\S]*?)^[ \\t]*```[ \\t]*$")
    private val CODE_BLOCK_OPEN_REGEX = Regex("(?m)^[ \\t]*```([^\\n`]*)\\n([\\s\\S]*)$")
    private val HEADER_REGEX = Regex("(?m)^#{1,6}\\s+")
    private val TABLE_LINE_REGEX = Regex("(?m)^(?=[^\\n]*---)[ \\t|:-]+$\\n?")          // under the head of a table
    // a star between two numbers is a sum, and a line inside a word belongs to a name ("turn_on_light")
    private val TIMES_REGEX = Regex("(\\d) ?\\* ?(?=\\d)")
    private val STARS_REGEX = Regex("\\*{1,3}([^*]+)\\*{1,3}")
    private val UNDERLINES_REGEX = Regex("(?<!\\w)_{1,3}([^_]+)_{1,3}(?!\\w)")
    private val BLOCKQUOTE_REGEX = Regex("(?m)^>\\s*")
    private val LIST_BULLET_REGEX = Regex("(?m)^[\\s]*[-*+]\\s+")
    private val LIST_NUMBER_REGEX = Regex("(?m)^[\\s]*\\d+\\.\\s+")
    private val INLINE_CODE_REGEX = Regex("`([^`]+)`")
    private val LINK_REGEX = Regex("\\[([^\\]]+)\\]\\([^)]+\\)")
    private val URL_REGEX = Regex("https?://[^\\s]+")
    private val HORIZONTAL_RULE_REGEX = Regex("(?m)^[-*_]{3,}\\s*$")

    // the HTML that models write; anything else in such brackets is none: "a < b", or a type such as List<String>
    private val HTML_REGEX = Regex(
        "(?i)</?(?:a|b|br|code|del|details|div|em|h[1-6]|hr|i|img|kbd|li|mark|ol|p|pre|s|small|span|strong|sub|summary|" +
            "sup|table|td|th|tr|u|ul)\\b[^>]*>"
    )

    // a formula between dollar signs (a sign such as "=" in it says that it is not money), then money: "$1,299.99",
    // "$5 million", "$20k"
    private val FORMULA_REGEX = Regex("\\$(?! )([^$\\n]*[=+^\\\\][^$\\n]*)(?<! )\\$(?!\\d)")
    private val SHORT_AMOUNTS = listOf("k" to "thousand", "mn?" to "million", "bn?" to "billion").map { (short, word) ->
        Regex("(?i)(\\$\\d[\\d,.]*) ?$short\\b") to word
    }
    private val MONEY_REGEX =
        Regex("(?i)\\$(\\d+(?:,\\d{3})*(?:\\.\\d+)?)( (?:thousand|million|billion|trillion)\\b)?")
    private val SHORT_FORMULA_REGEX = Regex("\\$\\$?([^$]+)\\$\\$?")
    private val PERCENT_NUM_REGEX = Regex("(\\d+)\\s*%")
    private val DEG_C_REGEX = Regex("(?i)(\\d+)\\s*°\\s*C\\b")
    private val DEG_F_REGEX = Regex("(?i)(\\d+)\\s*°\\s*F\\b")
    private val APPROX_REGEX = Regex("~(\\d+)")
    private val RANGE_REGEX = Regex("(\\d) ?\\u2013 ?(?=\\d)")
    private val FRACTION_REGEX = Regex("(\\d)/(?=\\d)")
    private val MINUS_REGEX = Regex("\\u2212 ?(?=\\d)")
    private val LESS_REGEX = Regex("< ?(?=\\d)")
    private val MORE_REGEX = Regex("> ?(?=\\d)")
    private val AT_REGEX = Regex("\\s*@\\s*")
    private val ARROWS_REGEX = Regex("->|→|=>|⇒")
    private val PLUS_REGEX = Regex("\\s*\\+\\s*")
    private val EQUALS_REGEX = Regex("\\s*=\\s*")
    private val TECH_PUNCT_REGEX = Regex("[~|^\\\\<>/#*_§©®™•●■◆▪▫◦★☆✓✔✕✖✗]")
    private val PAREN_REGEX = Regex("\\(([^)]+)\\)")
    private val DASH_REGEX = Regex("\\s*[\\u2012\\u2013\\u2014\\u2015\\u2212]\\s*")
    private val WHITESPACE_REGEX = Regex("[ \\t]+")
    private val MULTI_COMMA_REGEX = Regex("(\\s*,)+")
    private val COMMA_SPACE_REGEX = Regex("((?<=\\d),(?=\\d))|\\s*,\\s*")       // but "1,500" is one number
    private val MULTI_NEWLINE_REGEX = Regex("\\n\\s*\\n+")

    // What is said for a fenced block: a chart or diagram, which the web page draws, is named; other code is left out
    private fun sayBlock(m: MatchResult): String {
        val kind = m.groupValues[1].trim().lowercase().split(' ', '\t')[0]
        val code = m.groupValues[2]
        if ((kind == "mermaid" || kind == "mmd") && code.isNotBlank()) return "Here is a diagram."
        if (kind == "chart") {
            val d = runCatching { JSONObject(code) }.getOrNull()
            val labels = d?.optJSONArray("labels")?.length() ?: 0
            val series = d?.optJSONArray("series")
            val drawn = labels > 0 && series != null && series.length() > 0 &&
                (0 until series.length()).all { series.optJSONObject(it)?.optJSONArray("values")?.length() == labels }
            if (drawn) {
                val title = (d?.opt("title") as? String).orEmpty().trim()
                val end = if (title.isNotEmpty() && title.last() in ".!?") "" else "."
                return if (title.isEmpty()) "Here is a chart." else "Here is a chart: $title$end"
            }
        }
        return "[Code block omitted.]"
    }

    fun clean(raw: String): String {
        if (raw.isBlank()) return ""
        var text = raw.replace(LINE_END_REGEX, "\n")

        // 1. Thinking blocks
        text = text.replace(THINK_REGEX, "")
        text = text.replace(THINK_OPEN_REGEX, "")

        // 2. Code blocks
        text = text.replace(CODE_BLOCK_REGEX, ::sayBlock)
        text = text.replace(CODE_BLOCK_IN_LIST_REGEX, ::sayBlock)
        text = text.replace(CODE_BLOCK_OPEN_REGEX, ::sayBlock)

        // 3. Markdown structures
        text = text.replace(HEADER_REGEX, "")
        text = text.replace(TABLE_LINE_REGEX, "")
        text = text.replace(TIMES_REGEX, "$1 times ")
        text = text.replace(STARS_REGEX, "$1")
        text = text.replace(UNDERLINES_REGEX, "$1")
        text = text.replace(BLOCKQUOTE_REGEX, "")
        text = text.replace(LIST_BULLET_REGEX, "")
        text = text.replace(LIST_NUMBER_REGEX, "")
        text = text.replace(INLINE_CODE_REGEX, "$1")
        text = text.replace(LINK_REGEX, "$1")
        text = text.replace(URL_REGEX, "link")
        text = text.replace(HORIZONTAL_RULE_REGEX, "")
        text = text.replace(HTML_REGEX, " ")

        // 4. Units & symbols
        text = text.replace(FORMULA_REGEX, "$1")
        for ((amount, word) in SHORT_AMOUNTS) text = text.replace(amount, "$1 $word")
        // not "$1$2 dollars": some Android versions write "null" for a part that is not there
        text = text.replace(MONEY_REGEX) { it.groupValues[1] + it.groupValues[2] + " dollars" }
        text = text.replace(PERCENT_NUM_REGEX, "$1 percent")
        text = text.replace("%", " percent ")
        text = text.replace(DEG_C_REGEX, "$1 degrees Celsius")
        text = text.replace(DEG_F_REGEX, "$1 degrees Fahrenheit")
        text = text.replace("°", " degrees ")
        text = text.replace(APPROX_REGEX, "about $1")
        text = text.replace(RANGE_REGEX, "$1 to ")
        text = text.replace(FRACTION_REGEX, "$1 slash ")
        text = text.replace(MINUS_REGEX, "minus ")
        text = text.replace("&", " and ")
        text = text.replace(AT_REGEX, " at ")
        text = text.replace(ARROWS_REGEX, ", ")
        text = text.replace(LESS_REGEX, " less than ")
        text = text.replace(MORE_REGEX, " more than ")
        text = text.replace(PLUS_REGEX, " plus ")
        text = text.replace(EQUALS_REGEX, " equals ")
        text = text.replace(SHORT_FORMULA_REGEX, "$1")

        // 5. Strip all Unicode emojis, pictograms, and symbols
        val sb = StringBuilder(text.length)
        var i = 0
        while (i < text.length) {
            val cp = text.codePointAt(i)
            val charCount = Character.charCount(cp)
            val type = Character.getType(cp)

            val isEmojiOrPictogram = type == Character.OTHER_SYMBOL.toInt() ||
                (type == Character.MODIFIER_SYMBOL.toInt() && cp != '^'.code) ||
                cp == 0xFE0E || cp == 0xFE0F || cp == 0x200D ||
                (cp in 0x1F300..0x1FAFF) ||
                (cp in 0x2600..0x27BF) ||
                (cp in 0x1F600..0x1F64F) ||
                (cp in 0x1F680..0x1F6FF)

            if (!isEmojiOrPictogram) {
                sb.appendCodePoint(cp)
            }
            i += charCount
        }
        text = sb.toString()

        // 6. Technical punctuation and parentheses
        text = text.replace(TECH_PUNCT_REGEX, " ")
        text = text.replace(PAREN_REGEX, ", $1, ")
        text = text.replace(DASH_REGEX, ", ")

        // 7. Whitespace and punctuation cleanup
        text = text.replace(WHITESPACE_REGEX, " ")
        text = text.replace(MULTI_COMMA_REGEX, ",")
        text = text.replace(COMMA_SPACE_REGEX) { it.groupValues[1].ifEmpty { ", " } }
        text = text.replace(MULTI_NEWLINE_REGEX, "\n\n")

        return text.trim()
    }
}
