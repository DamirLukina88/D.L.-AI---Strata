package com.damirl.ray.tools

import android.content.ContextWrapper
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class PhoneToolRelayTest {

    // a server: calls to hand out, what came back, and how many polls or posts should fail first
    private class FakeLink(vararg calls: PhoneToolCall) : PhoneRelayLink {
        val waiting = calls.toMutableList()
        val posted = mutableListOf<Pair<String, String>>()
        var polls = 0
        var failPolls = 0
        var failPosts = 0

        override fun pending(): PhoneToolCall? {
            polls++
            if (failPolls > 0) { failPolls--; throw IOException("HTTP 502") }
            return waiting.removeFirstOrNull()
        }

        override fun post(id: String, result: String) {
            if (failPosts > 0) { failPosts--; throw IOException("reset") }
            posted += id to result
        }
    }

    private fun call(id: String, tool: String = "phone_get_battery") = PhoneToolCall(id, tool, JSONObject())

    @Test
    fun runsACallAndPostsItsResult() = runTest {
        val link = FakeLink(call("c1"))
        val ran = mutableListOf<String>()
        val relay = PhoneToolRelay(link, { name, _ -> ran += name; "Battery: 86%" }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        runCurrent()
        job.cancelAndJoin()
        assertEquals(listOf("phone_get_battery"), ran)
        assertEquals(listOf("c1" to "Battery: 86%"), link.posted)
    }

    @Test
    fun keepsPollingWhenThereIsNothingAndAfterABadPoll() = runTest {
        val link = FakeLink().apply { failPolls = 2 }
        val relay = PhoneToolRelay(link, { _, _ -> "" }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        runCurrent()
        link.waiting += call("c1")
        advanceTimeBy(5000)
        runCurrent()
        job.cancelAndJoin()
        assertEquals(listOf("c1" to ""), link.posted)
        assertTrue("polls: ${link.polls}", link.polls >= 4)
    }

    @Test
    fun aToolThatThrowsStillAnswers() = runTest {
        val link = FakeLink(call("c1"))
        val relay = PhoneToolRelay(link, { _, _ -> error("no camera") }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        runCurrent()
        job.cancelAndJoin()
        assertEquals(listOf("c1" to "Error executing tool: no camera"), link.posted)
    }

    @Test
    fun aResultThatDidNotArriveIsSentAgain() = runTest {
        val link = FakeLink(call("c1")).apply { failPosts = 2 }
        val relay = PhoneToolRelay(link, { _, _ -> "done" }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        advanceTimeBy(2000)
        runCurrent()
        job.cancelAndJoin()
        assertEquals(listOf("c1" to "done"), link.posted)
    }

    // a long poll: the server held the request for its wait (the fake clock jumps 20 s per poll) and answered empty,
    // so the next poll goes out at once; once the answers come back quickly, the relay waits pollMs between them again
    @Test
    fun aHeldEmptyAnswerIsFollowedAtOnce() = runTest {
        var clock = 0L
        var held = 3
        val link = object : PhoneRelayLink {
            var polls = 0
            override fun pending(): PhoneToolCall? {
                polls++
                if (held > 0) { held--; clock += 20_000 }
                return null
            }
            override fun post(id: String, result: String) {}
        }
        val relay = PhoneToolRelay(link, { _, _ -> "" }, 1000, StandardTestDispatcher(testScheduler), nowMs = { clock })
        val job = launch { relay.run() }
        runCurrent()
        assertEquals("three held polls, then one quick one that waits", 4, link.polls)
        advanceTimeBy(1001)
        runCurrent()
        assertEquals(5, link.polls)
        job.cancelAndJoin()
    }

    // a server without ?wait answers at once: the relay never asks more often than once per pollMs (300 ms of the
    // second went to the request, 700 ms are waited)
    @Test
    fun aQuickEmptyAnswerWaitsTheRestOfPollMs() = runTest {
        var clock = 0L
        val link = object : PhoneRelayLink {
            var polls = 0
            override fun pending(): PhoneToolCall? { polls++; clock += 300; return null }
            override fun post(id: String, result: String) {}
        }
        val relay = PhoneToolRelay(link, { _, _ -> "" }, 1000, StandardTestDispatcher(testScheduler), nowMs = { clock })
        val job = launch { relay.run() }
        runCurrent()
        assertEquals(1, link.polls)
        advanceTimeBy(650)
        runCurrent()
        assertEquals(1, link.polls)
        advanceTimeBy(100)
        runCurrent()
        assertEquals(2, link.polls)
        job.cancelAndJoin()
    }

    @Test
    fun stopsPollingWhenTheTurnEnds() = runTest {
        val link = FakeLink()
        val relay = PhoneToolRelay(link, { _, _ -> "" }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        advanceTimeBy(2500)
        runCurrent()
        job.cancelAndJoin()
        val polls = link.polls
        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(polls, link.polls)
    }

    // all tools are allowed on a locked phone when PRIVATE is empty
    @Test
    fun allToolsRunOnALockedPhone() = runTest {
        val link = FakeLink(call("c1", "phone_get_2fa_code"), call("c2", "phone_get_screen"))
        val relay = PhoneToolRelay(link, { name, _ -> "ran:$name" }, 1000, StandardTestDispatcher(testScheduler))
        val job = launch { relay.run() }
        runCurrent()
        job.cancelAndJoin()
        assertEquals(listOf("c1" to "ran:phone_get_2fa_code", "c2" to "ran:phone_get_screen"), link.posted)
        assertTrue(PhoneTools.PRIVATE.isEmpty())
    }

    @Test
    fun readsThePendingAnswer() {
        val call = parsePendingCall("""{"pending": {"id": "c1", "tool": "phone_control_media", "args": {"action": "pause"}}}""")
        assertEquals("c1", call?.id)
        assertEquals("phone_control_media", call?.tool)
        assertEquals("pause", call?.args?.getString("action"))
        assertNull(parsePendingCall("""{"pending": null}"""))
        assertNull(parsePendingCall("""{"pending": {"id": "", "tool": "x"}}"""))
        assertNull(parsePendingCall("<html>not json</html>"))
        assertEquals(0, parsePendingCall("""{"pending": {"id": "c1", "tool": "x"}}""")?.args?.length())
    }
}
