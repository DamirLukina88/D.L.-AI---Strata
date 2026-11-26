package com.damirl.ray.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LineBeforeToolTest {
    @Test
    fun theLineBeforeAToolIsSaid() {
        assertEquals("Let me check tomorrow's forecast for you.",
            lineBeforeTool(" Let me check tomorrow's forecast for you.\n", 0, "weather__get_weather"))
    }

    @Test
    fun onlyWhatCameSinceTheLastTool() {
        val text = "Let me look. Found it, now the details."
        assertEquals("Found it, now the details.", lineBeforeTool(text, "Let me look.".length, "web__fetch"))
    }

    @Test
    fun nothingBeforeAMusicToolOrWhenBlank() {
        assertNull(lineBeforeTool("Searching YouTube Music for it.", 0, "phone_play_music"))
        assertNull(lineBeforeTool("Pausing it.", 0, "phone__phone_control_media"))
        assertNull(lineBeforeTool("  \n", 0, "weather__get_weather"))
        assertNull(lineBeforeTool("", 0, "weather__get_weather"))
    }
}
