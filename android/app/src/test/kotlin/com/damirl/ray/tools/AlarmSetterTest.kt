package com.damirl.ray.tools

import android.content.ActivityNotFoundException
import android.content.ContextWrapper
import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Calendar
import java.util.TimeZone

// phone_set_alarm says "set" only when the phone's next alarm shows the asked time (2026-12-27: it said "Alarm
// successfully set" eight times while Android dropped the Clock app's start from the background)
class AlarmSetterTest {

    private val zone = TimeZone.getDefault()

    private fun at(day: Int, hour: Int, minute: Int): Long = Calendar.getInstance(zone).apply {
        clear()
        set(2026, Calendar.DECEMBER, day, hour, minute, 0)
    }.timeInMillis

    private val now = at(27, 20, 1)
    private val tomorrow10 = at(28, 10, 0)

    private class Fake(var next: Long?, val onStart: (Fake) -> Unit = {}) {
        var starts = 0
    }

    private fun setter(fake: Fake, clock: LongArray = longArrayOf(now)) = AlarmSetter(
        ContextWrapper(null),
        nextAlarmMs = { fake.next },
        nowMs = { clock[0] },
        sleepMs = { clock[0] += it },
        start = { _: Intent -> fake.starts++; fake.onStart(fake); false },
        waitMs = 1_000L
    )

    @Test
    fun expectedTriggerIsTodayOrTomorrow() {
        assertEquals(tomorrow10, AlarmSetter.expectedTrigger(now, 10, 0, zone))
        assertEquals(at(27, 21, 30), AlarmSetter.expectedTrigger(now, 21, 30, zone))
        assertEquals(at(28, 20, 1), AlarmSetter.expectedTrigger(now, 20, 1, zone))     // this very minute: tomorrow
    }

    @Test
    fun saysSetOnlyWhenTheNextAlarmShowsIt() {
        val fake = Fake(null) { it.next = tomorrow10 }
        val answer = setter(fake).set(10, 0, "Morning alarm")
        assertEquals(1, fake.starts)
        assertTrue(answer, answer.startsWith("Alarm set for 10:00 ('Morning alarm'): checked"))
    }

    @Test
    fun aDroppedStartIsReportedAsNotSet() {
        val fake = Fake(null)                               // Android dropped the start: nothing changes
        val answer = setter(fake).set(10, 0, "Morning alarm")
        assertTrue(answer, answer.startsWith("Alarm NOT set"))
        assertTrue(answer, answer.contains("no alarm set"))
        assertTrue(answer, answer.contains("Don't send it again"))
    }

    @Test
    fun anEarlierAlarmHidesTheResult() {
        val earlier = at(28, 7, 30)
        val answer = setter(Fake(earlier)).set(10, 0, "")
        assertTrue(answer, answer.startsWith("Sent the 10:00 alarm"))
        assertTrue(answer, answer.contains("Mon 07:30"))
    }

    @Test
    fun anAlarmAlreadyOnIsNotSentAgain() {
        val fake = Fake(tomorrow10)
        val answer = setter(fake).set(10, 0, "x")
        assertEquals(0, fake.starts)
        assertTrue(answer, answer.startsWith("An alarm for 10:00"))
    }

    @Test
    fun noClockAppAndBadTimes() {
        val noClock = AlarmSetter(ContextWrapper(null), nextAlarmMs = { null }, nowMs = { now }, sleepMs = {},
            start = { throw ActivityNotFoundException() })
        assertTrue(noClock.set(7, 0, "").contains("no clock app"))
        assertTrue(noClock.set(24, 0, "").startsWith("Error:"))
        assertTrue(noClock.set(7, 60, "").startsWith("Error:"))
    }

    @Test
    fun aSlowClockAppIsWaitedFor() {
        val clock = longArrayOf(now)
        val fake = Fake(null)
        val s = AlarmSetter(ContextWrapper(null),
            nextAlarmMs = { if (clock[0] - now >= 600) tomorrow10 else null },   // shows up after 0.6 s
            nowMs = { clock[0] }, sleepMs = { clock[0] += it }, start = { fake.starts++; false }, waitMs = 1_000L)
        assertTrue(s.set(10, 0, "").startsWith("Alarm set for 10:00"))
    }
}
