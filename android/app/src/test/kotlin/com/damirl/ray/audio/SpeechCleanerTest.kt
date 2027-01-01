package com.damirl.ray.audio

import org.junit.Assert.assertEquals
import org.junit.Test

class SpeechCleanerTest {
    @Test
    fun stripsStandardEmojis() {
        val input = "Hello world! 😄 Great job 🚀"
        assertEquals("Hello world! Great job", SpeechCleaner.clean(input))
    }

    @Test
    fun stripsPawPrintsEmoji() {
        val input = "Started a clean new session! What would you like to work on? 🐾"
        assertEquals("Started a clean new session! What would you like to work on?", SpeechCleaner.clean(input))
    }

    @Test
    fun stripsCompoundEmojis() {
        val input = "Family 👨‍👩‍👧‍👦 and check ✔ done."
        assertEquals("Family and check done.", SpeechCleaner.clean(input))
    }

    @Test
    fun translatesSymbolsAndPreservesNumbers() {
        val input = "Temp is 24°C, humidity 45%, and price is $50."
        assertEquals("Temp is 24 degrees Celsius, humidity 45 percent, and price is 50 dollars.", SpeechCleaner.clean(input))
    }

    /** The same list as tools/test_speech_text.py has for the server and the web app. */
    @Test
    fun readsNumbersAndNamesRight() {
        val spoken = mapOf(
            "It costs \$5 million." to "It costs 5 million dollars.",
            "\$1,299.99 in all" to "1,299.99 dollars in all",
            "\$20k, \$3M or \$2 bn" to "20 thousand dollars, 3 million dollars or 2 billion dollars",
            "between \$5 and \$10" to "between 5 dollars and 10 dollars",
            "~5 parts cost \$3.50" to "about 5 parts cost 3.50 dollars",
            "It is \u22125 °C outside." to "It is minus 5 degrees Celsius outside.",
            "-5 °C" to "-5 degrees Celsius",
            "3 \u2212 2 = 1" to "3 minus 2 equals 1",
            "1,500 files, 2,000,000 lines" to "1,500 files, 2,000,000 lines",
            "10\u201315 minutes, pages 3 \u2013 7" to "10 to 15 minutes, pages 3 to 7",
            "3/4 of it" to "3 slash 4 of it",
            "2*3*4 = 24" to "2 times 3 times 4 equals 24",
            "<5 ms in >90% of cases" to "less than 5 ms in more than 90 percent of cases",
            "\$E = mc^2\$" to "E equals mc 2",
            "\$a + b\$ costs \$5, \$x\$ nothing" to "a plus b costs 5 dollars, x nothing",
            "turn_on_light is _very_ __good__" to "turn on light is very good",
            "A List<String> is <b>fast</b><br>" to "A List String is fast",
            "**bold**, *italic* and ***both***" to "bold, italic and both",
            "one \u2014 two \u2013 three" to "one, two, three",
        )
        for ((written, heard) in spoken) assertEquals(written, heard, SpeechCleaner.clean(written))
    }

    @Test
    fun namesAChartInsteadOfReadingIt() {
        // the same examples as in tools/test_speech_text.py
        fun chart(title: String) = "```chart\n{\"title\": $title, \"labels\": [\"a\"], \"series\": [{\"name\": \"x\", \"values\": [1]}]}\n```"
        val spoken = mapOf(
            "Look:\n" + chart("\"Power in May\"") + "\nLess." to "Look:\nHere is a chart: Power in May.\nLess.",
            "So:\n```mermaid\nflowchart TD\nA --> B\n```" to "So:\nHere is a diagram.",
            chart("\"One\"") + "\n" + chart("\"Two\"") + "\nAll done." to "Here is a chart: One.\nHere is a chart: Two.\nAll done.",
            "```js\na\n```\n" + chart("\"After\"") + "\nThe end." to "[Code block omitted.]\nHere is a chart: After.\nThe end.",
            chart("\"Before\"") + "\n```py\nprint(1)\n```\nThe end." to "Here is a chart: Before.\n[Code block omitted.]\nThe end.",
            chart("\"Ray\\u0027s \\\"best\\\" May\"") to "Here is a chart: Ray's \"best\" May.",
            chart("\"  \"") to "Here is a chart.",
            chart("\"Is it warm?\"") to "Here is a chart: Is it warm?",
            "```mmd\ngraph TD\nA-->B\n```" to "Here is a diagram.",
            "So:\n" + chart("\"Cut\"").removeSuffix("\n```") to "So:\nHere is a chart: Cut.",
            "So:\n```chart\n{\"title\": \"Half\", \"labels\": [\"a\"" to "So:\n[Code block omitted.]",
            "```chart\n{\"title\": \"One is missing\", \"labels\": [\"a\", \"b\"], \"series\": [{\"values\": [1]}]}\n```" to "[Code block omitted.]",
            "```chart\n{\"title\": \"No values\", \"labels\": [\"a\"], \"series\": [1]}\n```" to "[Code block omitted.]",
            "1. Do this:\n   ```bash\n   ls\n   ```\n2. Then that." to "Do this:\n[Code block omitted.]\nThen that.",
            "| Room | Temp |\n|---|---:|\n| Bath | 23 °C |" to "Room Temp \n Bath 23 degrees Celsius",
            "Write to ann@example.com or @bob." to "Write to ann at example.com or at bob.",
        )
        for ((written, heard) in spoken) assertEquals(written, heard, SpeechCleaner.clean(written))
    }

    @Test
    fun keepsTheLinesOfAList() {
        assertEquals("You need:\nmilk\neggs\nbread", SpeechCleaner.clean("You need:\r\n\r\n- milk\r\n- eggs\r\n3. bread"))
    }
}
