package com.damirl.ray.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class HeadsetRouteTest {
    private val ray = "com.damirl.ray"
    private val google = "com.google.android.googlequicksearchbox/com.google.android.voicesearch.handsfree.HandsFreeActivity"
    private val rayAlias = "com.damirl.ray/com.damirl.ray.assistant.HeadsetVoiceA"
    private val picker = "com.android.intentresolver/.ResolverActivity"

    @Test
    fun anotherAppsSavedDefaultIsTaken() {
        assertEquals(google, HeadsetRoute.takenBy(google, listOf(google, rayAlias), ray))
    }

    @Test
    fun rayOrThePickerIsNotTaken() {
        assertNull(HeadsetRoute.takenBy(rayAlias, listOf(google, rayAlias), ray))
        assertNull(HeadsetRoute.takenBy(picker, listOf(google, rayAlias), ray))
        assertNull(HeadsetRoute.takenBy(null, emptyList(), ray))
    }

    @Test
    fun theAliasesTakeTurns() {
        assertEquals("com.damirl.ray.assistant.HeadsetVoiceB", HeadsetRoute.nextAlias(aliasAOn = true))
        assertEquals("com.damirl.ray.assistant.HeadsetVoiceA", HeadsetRoute.nextAlias(aliasAOn = false))
    }
}
