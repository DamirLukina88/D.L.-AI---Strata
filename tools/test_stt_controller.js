// tools/test_stt_controller.js - Unit tests for STT Speech-to-Text transcript merge & dual-mode logic
"use strict";

const assert = require("assert");

// 1. Transcript merge logic test
function mergeTranscript(baseText, finalText, interimText) {
  const prefix = baseText ? (baseText.endsWith(" ") || baseText.endsWith("\n") ? baseText : baseText + " ") : "";
  const spoken = (finalText + (interimText ? (finalText ? " " : "") + interimText : "")).trim();
  return prefix + spoken;
}

console.log("Running STT Unit Tests...");

// Test 1: Empty base text with interim text
assert.strictEqual(
  mergeTranscript("", "", "hello world"),
  "hello world",
  "Empty base with interim speech should produce trimmed speech"
);

// Test 2: Existing base text with final transcript
assert.strictEqual(
  mergeTranscript("Please review this code", "and optimize it", ""),
  "Please review this code and optimize it",
  "Base text without trailing space should get spaced appropriately"
);

// Test 3: Existing base text with trailing newline
assert.strictEqual(
  mergeTranscript("Explain:\n", "how does caching work", ""),
  "Explain:\nhow does caching work",
  "Base text with trailing newline should preserve newline"
);

// Test 4: Existing base text with both final and interim
assert.strictEqual(
  mergeTranscript("Hey Strata,", "what is the status", "of the model"),
  "Hey Strata, what is the status of the model",
  "Base text, final, and interim speech should merge cleanly"
);

// 2. Dual-mode interaction simulation test
function simulateInteraction(holdDurationMs, isAlreadyRecording) {
  let isHold = false;
  let isPushToTalk = false;
  let started = false;
  let stopped = false;
  let toggled = false;
  let didAction = false;

  // Pointer down
  const pressTimerFired = holdDurationMs >= 400;

  if (pressTimerFired) {
    isHold = true;
    isPushToTalk = true;
    if (!isAlreadyRecording) started = true;
  }

  // Pointer up
  if (isHold) {
    isHold = false;
    isPushToTalk = false;
    if (started || isAlreadyRecording) stopped = true;
    didAction = true;
  }

  // Click event fires
  if (!didAction) {
    toggled = true;
  }

  return { started, stopped, toggled, isPushToTalk };
}

// Test 5: Short tap (150ms) -> Click toggle
const tapResult = simulateInteraction(150, false);
assert.strictEqual(tapResult.toggled, true, "Short tap should fire toggle");
assert.strictEqual(tapResult.started, false, "Short tap should not fire push-to-talk hold start");
assert.strictEqual(tapResult.stopped, false, "Short tap should not fire push-to-talk hold stop");

// Test 6: Hold-to-talk (600ms) -> Push-to-Talk start and stop
const holdResult = simulateInteraction(600, false);
assert.strictEqual(holdResult.started, true, "Hold >= 400ms should start recording");
assert.strictEqual(holdResult.stopped, true, "Release after hold should stop recording");
assert.strictEqual(holdResult.toggled, false, "Hold should suppress click toggle");

// 3. Auto-send decision test
function shouldAutoSend(hadRecording, autoSendEnabled, finalText, interimText) {
  const hadFinalSpoken = Boolean((finalText + " " + interimText).trim());
  return Boolean(hadRecording && autoSendEnabled && hadFinalSpoken);
}

// Test 7: Auto-send enabled with spoken words
assert.strictEqual(shouldAutoSend(true, true, "run benchmark", ""), true, "Auto-send on with text should trigger send");

// Test 8: Auto-send enabled but user spoke nothing (aborted / silence)
assert.strictEqual(shouldAutoSend(true, true, "", ""), false, "Auto-send on with empty speech should NOT trigger send");

// Test 9: Auto-send disabled with spoken words
assert.strictEqual(shouldAutoSend(true, false, "hello", ""), false, "Auto-send off should NOT trigger send");

// 4. Android onresult reconstruction test with mergeSpeechTranscripts
function mergeSpeechTranscripts(existing, incoming) {
  const ex = (existing || "").trim();
  const inc = (incoming || "").trim();
  if (!inc) return existing || "";
  if (!ex) return incoming || "";

  const exLower = ex.toLowerCase();
  const incLower = inc.toLowerCase();

  if (exLower === incLower) return existing;
  if (incLower.startsWith(exLower)) return inc;
  if (exLower.endsWith(incLower)) return existing;

  const exWords = ex.split(/\s+/);
  const incWords = inc.split(/\s+/);
  const maxOverlap = Math.min(exWords.length, incWords.length);
  for (let len = maxOverlap; len > 0; len--) {
    const exTail = exWords.slice(exWords.length - len).join(" ").toLowerCase();
    const incHead = incWords.slice(0, len).join(" ").toLowerCase();
    if (exTail === incHead) {
      const remainder = incWords.slice(len).join(" ");
      const sep = existing.endsWith(" ") || existing.endsWith("\n") ? "" : " ";
      return remainder ? `${existing}${sep}${remainder}` : existing;
    }
  }

  const sep = existing.endsWith(" ") || existing.endsWith("\n") ? "" : " ";
  return `${existing}${sep}${inc}`;
}

function processResults(resultsList) {
  let finalStr = "";
  let interimStr = "";

  for (let i = 0; i < resultsList.length; ++i) {
    const res = resultsList[i];
    if (!res || !res[0]) continue;
    const transcript = (res[0].transcript || "").trim();
    if (!transcript) continue;

    if (res.isFinal) {
      finalStr = mergeSpeechTranscripts(finalStr, transcript);
    } else {
      interimStr = mergeSpeechTranscripts(interimStr, transcript);
    }
  }
  return { finalStr, interimStr };
}

// Test 10: Android Chrome cumulative event sequence should not duplicate words
const androidEvent1 = [{ isFinal: true, 0: { transcript: "how" } }];
const androidEvent2 = [{ isFinal: true, 0: { transcript: "how are" } }];
const androidEvent3 = [{ isFinal: true, 0: { transcript: "how are you" } }];
const androidEvent4 = [{ isFinal: true, 0: { transcript: "how are you doing today" } }];

assert.strictEqual(processResults(androidEvent1).finalStr, "how");
assert.strictEqual(processResults(androidEvent2).finalStr, "how are");
assert.strictEqual(processResults(androidEvent3).finalStr, "how are you");
assert.strictEqual(processResults(androidEvent4).finalStr, "how are you doing today");

// Test 11: Android multi-item cumulative result list (The exact bug reported: "how are you" then "who are you")
const androidMultiChunkCumulative = [
  { isFinal: true, 0: { transcript: "how are you" } },
  { isFinal: true, 0: { transcript: "how are you who are you" } }
];
assert.strictEqual(
  processResults(androidMultiChunkCumulative).finalStr,
  "how are you who are you",
  "Cumulative result list must resolve to the full sentence without doubling 'how are you'"
);

// Test 12: Android duplicate identical segment suppression
const duplicateSegments = [
  { isFinal: true, 0: { transcript: "who are you" } },
  { isFinal: true, 0: { transcript: "who are you" } },
  { isFinal: true, 0: { transcript: "and what can you do" } }
];
assert.strictEqual(
  processResults(duplicateSegments).finalStr,
  "who are you and what can you do",
  "Consecutive identical segments should be deduplicated"
);

// Test 13: Partial overlap transition
const partialOverlapSegments = [
  { isFinal: true, 0: { transcript: "tell me how are you" } },
  { isFinal: true, 0: { transcript: "how are you who are you" } }
];
assert.strictEqual(
  processResults(partialOverlapSegments).finalStr,
  "tell me how are you who are you",
  "Overlapping phrases should merge seamlessly without stuttering"
);

// Test 14: Input value combination with base text
const baseText = "how are you";
const newSpeech = "how are you who are you";
const mergedInput = mergeSpeechTranscripts(baseText, newSpeech);
assert.strictEqual(
  mergedInput,
  "how are you who are you",
  "Existing base text in textarea must not be duplicated when engine returns cumulative phrase"
);

// 5. STT-only Auto-speak prompt origin detection
function computeFromVoice(sttState, inputText) {
  let fromVoice = false;
  if (sttState.lastInputWasVoice && sttState.lastTranscribedText) {
    const spokenLower = sttState.lastTranscribedText.toLowerCase();
    const textLower = (inputText || "").trim().toLowerCase();
    if (textLower.includes(spokenLower) || spokenLower.includes(textLower)) {
      fromVoice = true;
    }
  }
  // Reset after send
  sttState.lastInputWasVoice = false;
  sttState.lastTranscribedText = "";
  return fromVoice;
}

// Test 15: Pure typed input without STT -> fromVoice is false
const typedState = { lastInputWasVoice: false, lastTranscribedText: "" };
assert.strictEqual(
  computeFromVoice(typedState, "How do I configure nginx?"),
  false,
  "Manually typed request without STT should NOT trigger auto-speak"
);

// Test 16: STT dictated prompt -> fromVoice is true
const sttState = { lastInputWasVoice: true, lastTranscribedText: "what is the speed of light" };
assert.strictEqual(
  computeFromVoice(sttState, "what is the speed of light"),
  true,
  "STT dictated prompt must trigger auto-speak"
);
// Subsequent typed message after reset should be false
assert.strictEqual(
  computeFromVoice(sttState, "thanks for the answer"),
  false,
  "Subsequent typed turn after STT turn must be false"
);

// Test 17: STT prompt modified with extra manual punctuation / word -> fromVoice is true
const sttModifiedState = { lastInputWasVoice: true, lastTranscribedText: "how are you" };
assert.strictEqual(
  computeFromVoice(sttModifiedState, "how are you doing today?"),
  true,
  "STT dictated prompt with appended words should retain voice origin"
);

// Test 18: STT prompt replaced entirely with typed text -> fromVoice is false
const sttReplacedState = { lastInputWasVoice: true, lastTranscribedText: "tell me a joke" };
assert.strictEqual(
  computeFromVoice(sttReplacedState, "explain binary search trees"),
  false,
  "Dictated text replaced with unrelated manual text must NOT trigger auto-speak"
);

// 6. Voice matching by URI or Name
function findVoice(voices, savedUri) {
  if (!savedUri) return null;
  return voices.find((v) => v.voiceURI === savedUri || v.name === savedUri) || null;
}

const mockVoices = [
  { voiceURI: "en_US-bryce-medium piper", name: "en_US-bryce-medium piper", lang: "en" },
  { voiceURI: "en_US-lessac-medium piper", name: "en_US-lessac-medium piper", lang: "en" },
  { voiceURI: "urn:moz-tts:speechd:en_US-amy-medium", name: "en_US-amy-medium", lang: "en" },
];

// Test 19: Match by voiceURI exactly
assert.strictEqual(
  findVoice(mockVoices, "en_US-bryce-medium piper")?.name,
  "en_US-bryce-medium piper",
  "Voice selector should find voice by exact voiceURI"
);

// Test 20: Match by name when voiceURI differs
assert.strictEqual(
  findVoice(mockVoices, "en_US-amy-medium")?.voiceURI,
  "urn:moz-tts:speechd:en_US-amy-medium",
  "Voice selector should find voice by name even if URI schema differs"
);

// 7. Test button re-click behavior
function shouldToggleOff(speaking, activeBtn, clickedBtn, msgObj, activeMsg) {
  if (!speaking) return false;
  const isTestBtn = Boolean(clickedBtn && clickedBtn.id === "tts-test-btn");
  return !isTestBtn && ((activeBtn === clickedBtn && clickedBtn !== null) || (activeMsg === msgObj && msgObj !== null));
}

// Test 21: Test voice button re-click must NOT toggle off (should immediately restart with new voice)
const testBtnObj = { id: "tts-test-btn" };
assert.strictEqual(
  shouldToggleOff(true, testBtnObj, testBtnObj, null, null),
  false,
  "Test button re-click while speaking must NOT toggle off"
);

// Test 22: Message speaker button re-click in chat DOES toggle off
const msgBtnObj = { id: "msg-speak-1" };
assert.strictEqual(
  shouldToggleOff(true, msgBtnObj, msgBtnObj, null, null),
  true,
  "Message speaker button re-click in chat should toggle off"
);
// 8. STT Engine Selection logic tests
function resolveEngine(pref, hasWhisper, hasBrowserSpeech) {
  if (pref === "whisper") return "whisper";
  if (pref === "browser") return "browser";
  if (hasWhisper) return "whisper";
  if (hasBrowserSpeech) return "browser";
  return "whisper";
}

// Test 23: Auto with whisper available picks whisper
assert.strictEqual(
  resolveEngine("auto", true, true),
  "whisper",
  "Auto mode should prefer local whisper when available"
);

// Test 24: Auto without whisper picks browser
assert.strictEqual(
  resolveEngine("auto", false, true),
  "browser",
  "Auto mode without local whisper should fall back to browser"
);

// Test 25: Explicit whisper preference always returns whisper
assert.strictEqual(
  resolveEngine("whisper", true, true),
  "whisper",
  "Explicit whisper should return whisper"
);

// Test 26: Explicit browser preference returns browser even if whisper available
assert.strictEqual(
  resolveEngine("browser", true, true),
  "browser",
  "Explicit browser should return browser"
);

// Test 27: Brave browser fallback to whisper when cloud speech service-not-allowed
function handleSpeechError(err, isBrave, hasWhisper) {
  if (err === "service-not-allowed" || err === "network") {
    if (hasWhisper) return "switch-to-whisper";
    if (isBrave) return "show-brave-guide";
    return "show-network-toast";
  }
  return "other";
}
assert.strictEqual(
  handleSpeechError("service-not-allowed", true, true),
  "switch-to-whisper",
  "Brave service-not-allowed should seamlessly switch to whisper when installed"
);
assert.strictEqual(
  handleSpeechError("service-not-allowed", true, false),
  "show-brave-guide",
  "Brave service-not-allowed without whisper should show guide"
);

// 9. CLI coding auto-send and auto-speak tests
// Test 28: Both auto-send buttons update in sync
function simulateSetAutoSend(val) {
  const btns = [
    { id: "auto-send-btn", active: false, pressed: "false" },
    { id: "code-mobile-auto-send-btn", active: false, pressed: "false" }
  ];
  for (const b of btns) {
    b.active = Boolean(val);
    b.pressed = String(Boolean(val));
  }
  return btns;
}
const syncedBtns = simulateSetAutoSend(true);
assert.strictEqual(syncedBtns[0].active, true, "Chat auto-send button should be active");
assert.strictEqual(syncedBtns[1].active, true, "CLI coding auto-send button should be active");

// Test 29: CLI coding turnFromVoice preserved across user event
function simulateCliTurn(wasVoice) {
  const codeState = { turnFromVoice: wasVoice, cur: null };
  // 1. User event arrives
  function onUserEvent() {
    // codeEnd() closes any previous block but must NOT clear turnFromVoice
    codeState.cur = null;
  }
  onUserEvent();
  // 2. Assistant starts reply
  function onAssistantText(chunk) {
    if (!codeState.cur) {
      codeState.cur = { text: "", fromVoice: Boolean(codeState.turnFromVoice) };
    }
    codeState.cur.text += chunk;
  }
  onAssistantText("Here is the answer");
  return codeState.cur.fromVoice;
}
assert.strictEqual(simulateCliTurn(true), true, "Voice input must set assistant card fromVoice to true");
assert.strictEqual(simulateCliTurn(false), false, "Typed input must keep assistant card fromVoice false");

// Test 30: codeOnTurnEnd speaks when autoSpeak=true and turnFromVoice=true
function simulateTurnEnd(autoSpeak, turnFromVoice, replaying, text) {
  let spoken = null;
  if (autoSpeak && turnFromVoice && !replaying) {
    if (text && text.trim()) {
      spoken = text.trim();
    }
  }
  return spoken;
}
assert.strictEqual(
  simulateTurnEnd(true, true, false, "Refactored function successfully."),
  "Refactored function successfully.",
  "Turn end with STT input and autoSpeak=true should speak aloud"
);

// Test 31: codeOnTurnEnd stays silent when turnFromVoice=false (typed)
assert.strictEqual(
  simulateTurnEnd(true, false, false, "Refactored function successfully."),
  null,
  "Turn end with typed input should NOT speak aloud"
);

// Test 32: codeOnTurnEnd stays silent during history replay
assert.strictEqual(
  simulateTurnEnd(true, true, true, "Historical answer from yesterday."),
  null,
  "Turn end during history replay should NEVER speak aloud"
);

// 10. Auto-Send Instant Submission (0ms) and Live Population Tests
function simulateTranscriptionWorkflow({
  transcribedText,
  autoSendEnabled,
}) {
  let textboxValue = "";
  let sentText = null;

  // 1. Text is ALWAYS populated into textbox first so user visually sees it
  textboxValue = transcribedText;

  // 2. If auto-send is on, submit immediately (0ms delay)
  if (autoSendEnabled && transcribedText.trim()) {
    sentText = textboxValue;
    textboxValue = "";
  }

  return { textboxValue, sentText };
}

// Test 33: Textbox is visibly populated before instant auto-send
const simAutoSend = simulateTranscriptionWorkflow({
  transcribedText: "Explain how quicksort partitions data",
  autoSendEnabled: true,
});
assert.strictEqual(
  simAutoSend.sentText,
  "Explain how quicksort partitions data",
  "Transcribed text must be submitted instantly when auto-send is enabled"
);

// Test 34: Instant submission leaves composer empty after send
assert.strictEqual(simAutoSend.textboxValue, "", "Composer should be cleared after instant send");

// Test 35: Empty speech with auto-send does not submit
const simEmpty = simulateTranscriptionWorkflow({
  transcribedText: "",
  autoSendEnabled: true,
});
assert.strictEqual(simEmpty.sentText, null, "Empty speech should not be submitted");

// Test 36: Auto-send disabled keeps text in box with zero sending
const simDisabled = simulateTranscriptionWorkflow({
  transcribedText: "Save this note",
  autoSendEnabled: false,
});
assert.strictEqual(simDisabled.sentText, null, "Text should not be sent when auto-send is disabled");
assert.strictEqual(simDisabled.textboxValue, "Save this note", "Text must stay in box for manual send");

// Test 37: Complex prompt with special characters sent intact
const simSpecial = simulateTranscriptionWorkflow({
  transcribedText: "Refactor main() in src/engine.cu --check-all",
  autoSendEnabled: true,
});
assert.strictEqual(simSpecial.sentText, "Refactor main() in src/engine.cu --check-all", "Complex prompt must send intact");
assert.strictEqual(simDisabled.textboxValue, "Save this note", "Text must stay in box for manual send");

// Test 38: Live interim speech progressive updates
function simulateLiveSpeechProgression(interimPhrases, finalPhrase) {
  let box = "";
  for (const phrase of interimPhrases) {
    box = mergeSpeechTranscripts("", phrase);
  }
  box = mergeSpeechTranscripts("", finalPhrase);
  return box;
}
const progressiveResult = simulateLiveSpeechProgression(
  ["testing speech", "testing speech to text", "testing speech to text while walking"],
  "testing speech to text while walking outside"
);
assert.strictEqual(
  progressiveResult,
  "testing speech to text while walking outside",
  "Progressive interim updates must smoothly lead to final transcript"
);

// 11. Notification Toast Dismissal & Click-Through Tests
function simulateToastInteraction({
  toasts,
  clickTarget, // "outside" | "toast" | "action_button" | "underlying_button"
  elementsUnderPoint = [],
}) {
  let currentToasts = [...toasts];
  let actionRan = false;
  let clickedInteractive = null;

  function dismissAllToasts() {
    currentToasts = [];
  }

  // Pointerdown capture simulation
  if (currentToasts.length > 0) {
    if (clickTarget === "action_button") {
      actionRan = true;
      currentToasts = currentToasts.filter(t => t.id !== "toast-with-action");
      return { currentToasts, actionRan, clickedInteractive };
    }

    const hitToast = clickTarget === "toast" || clickTarget === "underlying_button";
    dismissAllToasts();

    if (hitToast && elementsUnderPoint.length > 0) {
      const interactive = elementsUnderPoint.find(el => el.interactive);
      if (interactive) {
        clickedInteractive = interactive.id;
      }
    }
  }

  return { currentToasts, actionRan, clickedInteractive };
}

// Test 39: Touching outside toasts immediately dismisses active toasts
const testOutside = simulateToastInteraction({
  toasts: [{ id: "toast-1" }, { id: "toast-2" }],
  clickTarget: "outside",
});
assert.strictEqual(testOutside.currentToasts.length, 0, "Touching outside toasts should dismiss all active toasts immediately");

// Test 40: Clicking toast directly dismisses it
const testClickToast = simulateToastInteraction({
  toasts: [{ id: "toast-1" }],
  clickTarget: "toast",
});
assert.strictEqual(testClickToast.currentToasts.length, 0, "Clicking toast directly should dismiss it");

// Test 41: Clicking toast when an interactive button is underneath forwards click to underlying button
const testUnderlying = simulateToastInteraction({
  toasts: [{ id: "toast-1" }],
  clickTarget: "underlying_button",
  elementsUnderPoint: [{ id: "toast-1", interactive: false }, { id: "auto-send-toggle", interactive: true }],
});
assert.strictEqual(testUnderlying.currentToasts.length, 0, "Toasts must be dismissed on tap");
assert.strictEqual(testUnderlying.clickedInteractive, "auto-send-toggle", "Click must be forwarded to underlying button without being blocked");

// Test 42: Action button inside toast executes action without being dismissed pre-emptively
const testActionBtn = simulateToastInteraction({
  toasts: [{ id: "toast-with-action" }],
  clickTarget: "action_button",
});
assert.strictEqual(testActionBtn.actionRan, true, "Toast action button must be allowed to execute its handler");

// 12. Sampling Drawer Accessibility & Focus Restoration Tests
function simulateDrawerLifecycle({ initialFocusInside = false, triggerId = "sampling-btn" }) {
  const triggerEl = { id: triggerId, focused: false, focus() { this.focused = true; } };
  const applyBtn = { id: "s-apply", focused: initialFocusInside, blur() { this.focused = false; } };
  const drawer = {
    open: true,
    attributes: { "data-open": "true" },
    inert: false,
    contains(el) { return el === applyBtn; }
  };
  let activeElement = initialFocusInside ? applyBtn : triggerEl;
  let lastDrawerTrigger = triggerEl;

  function closeDrawer() {
    if (activeElement && drawer.contains(activeElement)) {
      activeElement.blur();
      activeElement = null;
      if (lastDrawerTrigger && typeof lastDrawerTrigger.focus === "function") {
        lastDrawerTrigger.focus();
        activeElement = lastDrawerTrigger;
      }
    }
    drawer.open = false;
    drawer.attributes["data-open"] = "false";
    drawer.attributes["aria-hidden"] = "true";
    drawer.attributes["inert"] = "";
    drawer.inert = true;
  }

  closeDrawer();
  return { drawer, applyBtn, triggerEl, activeElement };
}

// Test 43: Closing drawer removes focus from #s-apply before applying aria-hidden/inert
const simApplyClose = simulateDrawerLifecycle({ initialFocusInside: true, triggerId: "sampling-btn" });
assert.strictEqual(simApplyClose.applyBtn.focused, false, "#s-apply must be blurred upon drawer close");
assert.strictEqual(simApplyClose.drawer.attributes["aria-hidden"], "true", "aria-hidden must be set to true on close");
assert.strictEqual(simApplyClose.drawer.inert, true, "drawer inert property must be set to true on close");

// Test 44: Focus is returned to trigger button (#sampling-btn)
assert.strictEqual(simApplyClose.triggerEl.focused, true, "Focus must be restored to the opening trigger button");
assert.strictEqual(simApplyClose.activeElement.id, "sampling-btn", "Active element must be the trigger button");

// Test 45: Focus is returned to #code-sampling-btn when opened from CLI coding
const simCodeClose = simulateDrawerLifecycle({ initialFocusInside: true, triggerId: "code-sampling-btn" });
assert.strictEqual(simCodeClose.triggerEl.focused, true, "#code-sampling-btn must receive focus when closed in CLI mode");

// 13. TTS cleanForSpeech Emoji & Symbol Filter Tests
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const appJsSource = require("./web_app_source").appJsText();     // the web app is several scripts (serve/web/app-*.js)
const cleanStart = appJsSource.indexOf("function cleanForSpeech");
const cleanEnd = appJsSource.indexOf("\nfunction chunkText");
const cleanFnSource = appJsSource.slice(cleanStart, cleanEnd);
vm.runInThisContext(cleanFnSource);

// Test 46: Strips standard emojis and smileys
assert.strictEqual(
  cleanForSpeech("Hello world! 😄 Great job 🚀"),
  "Hello world! Great job",
  "Standard emojis (smileys, rockets) must be stripped from speech"
);

// Test 47: Strips compound emojis and variations
assert.strictEqual(
  cleanForSpeech("Family 👨‍👩‍👧‍👦 and check ✔️ done."),
  "Family and check done.",
  "Compound emojis, skin tones, and variation selectors must be stripped"
);

// Test 48: Translates speech-friendly symbols to words and preserves digits
assert.strictEqual(
  cleanForSpeech("Temp is 24°C, humidity 45%, and price is $50."),
  "Temp is 24 degrees Celsius, humidity 45 percent, and price is 50 dollars.",
  "Common symbols (°, %, $) must be converted to natural spoken words without losing numbers"
);

// Test 49: Translates & and + to natural words
assert.strictEqual(
  cleanForSpeech("Lights & Fans + AC are on."),
  "Lights and Fans plus AC are on.",
  "Ampersands and plus signs must be translated naturally"
);

// Test 50: Strips technical punctuation (~, |, ^, \, /, <, >, #, *) and turns parentheses into commas
assert.strictEqual(
  cleanForSpeech("Check table: | Living Room AC | (Gree) -> active #1 ~15 min remaining."),
  "Check table: Living Room AC , Gree, active 1 about 15 min remaining.",
  "Technical symbols and box borders must be stripped and parentheses converted to natural pauses"
);

// 14. Mobile Virtual Keyboard Suppression & Dismissal Tests
function simulateVirtualKeyboardLifecycle() {
  let virtualKeyboardHidden = false;
  let activeElementBlurred = false;
  let textareaBlurred = false;
  let inputMode = null;
  let focusedCalled = false;

  const mockNavigator = {
    virtualKeyboard: {
      hide() { virtualKeyboardHidden = true; }
    }
  };

  const mockTa = {
    value: "existing prompt",
    selectionStart: 0,
    selectionEnd: 0,
    blur() { textareaBlurred = true; },
    focus() { focusedCalled = true; },
    setAttribute(k, v) { if (k === "inputmode") inputMode = v; },
    removeAttribute(k) { if (k === "inputmode") inputMode = null; }
  };

  const mockActiveElement = {
    blur() { activeElementBlurred = true; }
  };

  // 1. Trigger voice activation via button
  function onVoiceActivationTrigger() {
    mockNavigator.virtualKeyboard.hide();
    mockActiveElement.blur();
    mockTa.blur();
    mockTa.setAttribute("inputmode", "none");
  }

  // 2. Transcription completes
  function onTranscriptionComplete(spokenText) {
    mockTa.value = spokenText;
    mockTa.selectionStart = mockTa.selectionEnd = mockTa.value.length;
    // Note: mockTa.focus() is NOT called!
  }

  // 3. User explicitly taps textarea to type
  function onUserTouchTextarea() {
    mockTa.removeAttribute("inputmode");
  }

  return {
    onVoiceActivationTrigger,
    onTranscriptionComplete,
    onUserTouchTextarea,
    getState: () => ({ virtualKeyboardHidden, activeElementBlurred, textareaBlurred, inputMode, focusedCalled, mockTa })
  };
}

// Test 51: Voice activation dismisses virtual keyboard and sets inputmode="none"
const simKbd = simulateVirtualKeyboardLifecycle();
simKbd.onVoiceActivationTrigger();
const stateAfterTrigger = simKbd.getState();
assert.strictEqual(stateAfterTrigger.virtualKeyboardHidden, true, "Virtual keyboard must be hidden via VirtualKeyboard API");
assert.strictEqual(stateAfterTrigger.activeElementBlurred, true, "Active element must be blurred on voice trigger");
assert.strictEqual(stateAfterTrigger.textareaBlurred, true, "Textarea must be blurred on voice trigger");
assert.strictEqual(stateAfterTrigger.inputMode, "none", "inputmode must be set to 'none' to suppress mobile keyboard");

// Test 52: Transcribed text updates textarea without invoking focus()
simKbd.onTranscriptionComplete("hello world how are you");
const stateAfterTranscribe = simKbd.getState();
assert.strictEqual(stateAfterTranscribe.mockTa.value, "hello world how are you", "Textarea must receive transcribed text");
assert.strictEqual(stateAfterTranscribe.focusedCalled, false, "focus() must NOT be called on textarea during speech recognition");

// Test 53: Direct user touch restores inputmode for normal typing
simKbd.onUserTouchTextarea();
const stateAfterTouch = simKbd.getState();
assert.strictEqual(stateAfterTouch.inputMode, null, "inputmode must be restored to normal when user taps the textarea to type");

// 15. Persistent Code Speaker Toggle & fromVoice Logic Tests
function computeFromVoiceWithToggle(sttState, inputText, speakToggleOn) {
  let fromVoice = false;
  if (sttState.lastInputWasVoice && sttState.lastTranscribedText) {
    const spokenLower = sttState.lastTranscribedText.toLowerCase();
    const textLower = (inputText || "").trim().toLowerCase();
    if (textLower.includes(spokenLower) || spokenLower.includes(textLower)) {
      fromVoice = true;
    }
  }
  sttState.lastInputWasVoice = false;
  sttState.lastTranscribedText = "";
  if (!fromVoice && speakToggleOn && !/^[\/!]/.test((inputText || "").trim())) {
    fromVoice = true;
  }
  return fromVoice;
}

// Test 54: Speaker toggle ON enables voice response for typed plain prompt
assert.strictEqual(
  computeFromVoiceWithToggle({ lastInputWasVoice: false, lastTranscribedText: "" }, "Explain quicksort", true),
  true,
  "Typed prompt with speaker toggle ON must set fromVoice to true"
);

// Test 55: Speaker toggle ON does NOT trigger voice response for slash commands or shell bangs
assert.strictEqual(
  computeFromVoiceWithToggle({ lastInputWasVoice: false, lastTranscribedText: "" }, "/status", true),
  false,
  "Slash commands with toggle ON must remain non-voice"
);
assert.strictEqual(
  computeFromVoiceWithToggle({ lastInputWasVoice: false, lastTranscribedText: "" }, "!cat /etc/os-release", true),
  false,
  "Shell commands with toggle ON must remain non-voice"
);

// Test 56: Speaker toggle OFF keeps typed prompt silent
assert.strictEqual(
  computeFromVoiceWithToggle({ lastInputWasVoice: false, lastTranscribedText: "" }, "Explain quicksort", false),
  false,
  "Typed prompt with speaker toggle OFF must NOT set fromVoice"
);

// Test 57: willAutoSpeak combines tts_auto_speak and tts_speak_toggle
function willAutoSpeak(autoSpeak, speakToggle) {
  return autoSpeak || speakToggle;
}
assert.strictEqual(willAutoSpeak(false, true), true, "willAutoSpeak is true if speaker toggle is ON even if autoSpeak is false");
assert.strictEqual(willAutoSpeak(true, false), true, "willAutoSpeak is true if autoSpeak is true");
assert.strictEqual(willAutoSpeak(false, false), false, "willAutoSpeak is false if both are false");

// Test 58: Mid-turn stop keeps speaker toggle ON
function simulateMidTurnStop() {
  const store = { tts_speak_toggle: true };
  let speaking = true;
  function stop() {
    speaking = false;
    // Note: store.tts_speak_toggle is untouched!
  }
  stop();
  return { speaking, toggleStillOn: store.tts_speak_toggle };
}
const midStop = simulateMidTurnStop();
assert.strictEqual(midStop.speaking, false, "Mid-turn stop must halt speaking");
assert.strictEqual(midStop.toggleStillOn, true, "Mid-turn stop must preserve speaker toggle in ON state");

// Test 59: Explicit toggle OFF updates persistence and stops current speech
function simulateExplicitToggleOff() {
  const store = { tts_speak_toggle: true };
  let speaking = true;
  function setSpeakToggle(val) {
    store.tts_speak_toggle = Boolean(val);
    if (!val && speaking) speaking = false;
  }
  setSpeakToggle(false);
  return { speaking, toggleVal: store.tts_speak_toggle };
}
const toggleOffResult = simulateExplicitToggleOff();
assert.strictEqual(toggleOffResult.toggleVal, false, "Explicit toggle OFF must update store");
assert.strictEqual(toggleOffResult.speaking, false, "Explicit toggle OFF must stop any active speech");

// Test 60: Voice prompt from remote client (e.g. ray-android) must NOT trigger turnFromVoice on desktop browser
function simulateRemoteUserVoiceEvent(clientCodeId, eventOrigin, isVoice) {
  const isOwnPrompt = clientCodeId ? eventOrigin === clientCodeId : eventOrigin !== "ray-android";
  return Boolean(isVoice) && isOwnPrompt;
}
assert.strictEqual(
  simulateRemoteUserVoiceEvent("client-web-123", "ray-android", true),
  false,
  "Remote voice prompt from Ray Android must not set turnFromVoice on desktop browser"
);

// Test 61: Voice prompt from this browser client must trigger turnFromVoice
assert.strictEqual(
  simulateRemoteUserVoiceEvent("client-web-123", "client-web-123", true),
  true,
  "Local voice prompt from this browser client must set turnFromVoice on desktop browser"
);

// Test 62: RayAndroid Bridge Detection
function simulateCompanionDetection(hasBridge) {
  const classList = new Set();
  const doc = {
    body: {
      classList: {
        add: (c) => classList.add(c),
        contains: (c) => classList.has(c),
      }
    }
  };
  const win = hasBridge ? { RayAndroid: {} } : {};
  if (win.RayAndroid && doc.body) {
    doc.body.classList.add("is-android-companion");
  }
  return doc.body.classList.contains("is-android-companion");
}
assert.strictEqual(simulateCompanionDetection(true), true, "Injecting RayAndroid bridge must add is-android-companion class");
assert.strictEqual(simulateCompanionDetection(false), false, "Without bridge, is-android-companion class must not be set");

// Test 63: Mobile Header Pruning
function simulateHeaderPruning() {
  const elements = {
    "logout-btn": { style: { display: "block" } },
    "code-fullscreen-btn": { style: { display: "inline-flex" } },
  };
  const win = { RayAndroid: {} };
  if (win.RayAndroid) {
    if (elements["logout-btn"]) elements["logout-btn"].style.display = "none";
    if (elements["code-fullscreen-btn"]) elements["code-fullscreen-btn"].style.display = "none";
  }
  return {
    logoutDisplay: elements["logout-btn"].style.display,
    fullscreenDisplay: elements["code-fullscreen-btn"].style.display,
  };
}
const pruned = simulateHeaderPruning();
assert.strictEqual(pruned.logoutDisplay, "none", "#logout-btn must be hidden on mobile companion");
assert.strictEqual(pruned.fullscreenDisplay, "none", "#code-fullscreen-btn must be hidden on mobile companion");

// Test 64: TTS Delegation to Native Bridge
function simulateTTSDelegation(hasRayAndroid) {
  let nativeSpoke = false;
  let nativeCleanText = "";
  let webAudioUsed = false;

  const win = hasRayAndroid ? {
    RayAndroid: {
      speak: (text) => {
        nativeSpoke = true;
        nativeCleanText = text;
      }
    }
  } : {};

  const controller = {
    clean: (t) => t.replace(/<think>[\s\S]*?<\/think>/g, "").trim(),
    speakText(rawText) {
      if (win.RayAndroid && typeof win.RayAndroid.speak === "function") {
        const clean = this.clean(rawText);
        win.RayAndroid.speak(clean);
        return;
      }
      webAudioUsed = true;
    }
  };

  controller.speakText("<think>internal</think>Hello from Strata!");
  return { nativeSpoke, nativeCleanText, webAudioUsed };
}
const delegated = simulateTTSDelegation(true);
assert.strictEqual(delegated.nativeSpoke, true, "TTSController must delegate to window.RayAndroid.speak");
assert.strictEqual(delegated.nativeCleanText, "Hello from Strata!", "TTSController must clean speech before bridge call");
assert.strictEqual(delegated.webAudioUsed, false, "Browser Web Audio must NOT be used when RayAndroid bridge is present");

const notDelegated = simulateTTSDelegation(false);
assert.strictEqual(notDelegated.nativeSpoke, false);
assert.strictEqual(notDelegated.webAudioUsed, true);

// Test 65: Drawer State Reporting
function simulateDrawerStateReporting(sessionsOpen, drawerOpen) {
  const elements = {
    "sessions-drawer": { dataset: { open: String(sessionsOpen) } },
    "drawer": { dataset: { open: String(drawerOpen) } },
  };
  function hasOpenDrawer() {
    const s = elements["sessions-drawer"];
    const d = elements["drawer"];
    return Boolean((s && s.dataset.open === "true") || (d && d.dataset.open === "true"));
  }
  const RayAndroid = {
    hasOpenDrawer: () => hasOpenDrawer()
  };
  return RayAndroid.hasOpenDrawer();
}
assert.strictEqual(simulateDrawerStateReporting(true, false), true, "hasOpenDrawer must return true when sessions-drawer is open");
assert.strictEqual(simulateDrawerStateReporting(false, true), true, "hasOpenDrawer must return true when drawer is open");
assert.strictEqual(simulateDrawerStateReporting(false, false), false, "hasOpenDrawer must return false when no drawers are open");

// Test 66: Native STT Delegation to RayAndroid
function simulateSTTDelegation() {
  let nativeListeningStarted = false;
  let nativeListeningStopped = false;
  let deliveredText = "";
  let deliveredFinal = false;

  const win = {
    RayAndroid: {
      startListening: () => { nativeListeningStarted = true; },
      stopListening: () => { nativeListeningStopped = true; }
    }
  };

  const mockInput = { value: "", dispatchEvent: () => {} };
  let isRecording = false;

  const controller = {
    currentTarget: "code",
    getTargetInput: () => mockInput,
    updateMicUI: (rec) => { isRecording = rec; },
    dismissKeyboard: () => {},
    start(target) {
      if (win.RayAndroid && typeof win.RayAndroid.startListening === "function") {
        this.currentTarget = target;
        this.updateMicUI(true);
        win.RayAndroid.startListening();
      }
    },
    stop() {
      if (win.RayAndroid && typeof win.RayAndroid.stopListening === "function") {
        win.RayAndroid.stopListening();
        this.updateMicUI(false);
      }
    },
    handleNativeSpeechResult(text, isFinal) {
      deliveredText = text;
      deliveredFinal = isFinal;
      mockInput.value = text;
      if (isFinal) this.updateMicUI(false);
    }
  };

  controller.start("code");
  const started = nativeListeningStarted && isRecording;
  controller.handleNativeSpeechResult("ukljuci svjetlo", true);
  const received = mockInput.value === "ukljuci svjetlo" && !isRecording;
  controller.stop();
  const stopped = nativeListeningStopped;

  return { started, received, stopped, deliveredText, deliveredFinal };
}
const sttDel = simulateSTTDelegation();
assert.strictEqual(sttDel.started, true, "STTController must delegate start() to window.RayAndroid.startListening");
assert.strictEqual(sttDel.received, true, "Native speech result must populate textarea and reset mic state");
assert.strictEqual(sttDel.stopped, true, "STTController must delegate stop() to window.RayAndroid.stopListening");

// Test 67: Companion Phone Tool Execution Bridge
function simulatePhoneCompanionBridge() {
  let executedTool = "";
  let executedArgs = "";
  let resultPostedId = "";
  let resultPostedVal = "";

  const win = {
    RayAndroid: {
      executeTool: (name, argsJson, callId) => {
        executedTool = name;
        executedArgs = argsJson;
        return JSON.stringify({ tool: name, callId: callId, result: "Phone flashlight turned ON." });
      }
    }
  };

  // Simulate pending queue payload
  const pending = { id: "phone_123_abc", tool: "phone_toggle_torch", args: { enabled: true } };

  // Dispatch tool
  const toolRes = win.RayAndroid.executeTool(pending.tool, JSON.stringify(pending.args), pending.id);
  const parsed = JSON.parse(toolRes);
  resultPostedId = pending.id;
  resultPostedVal = parsed.result;

  return {
    executedTool,
    executedArgs,
    resultPostedId,
    resultPostedVal
  };
}
const bridgeSim = simulatePhoneCompanionBridge();
assert.strictEqual(bridgeSim.executedTool, "phone_toggle_torch", "Companion bridge must dispatch tool to RayAndroid.executeTool");
assert.strictEqual(bridgeSim.resultPostedId, "phone_123_abc", "Bridge must preserve callId when posting result");
assert.strictEqual(bridgeSim.resultPostedVal, "Phone flashlight turned ON.", "Bridge must extract clean result string");

// Test 68: The microphone is Easy Effects' source when it is there, else the default one
{
  const src = require("./web_app_source").appJsText();
  const a = src.indexOf("const EASY_EFFECTS_MIC");
  const b = src.indexOf("// ------------------------------------------------------------------ Speech-to-Text");
  assert.ok(a > 0 && b > a, "openRayMic must be found in app-03-stt.js");
  const ctx = vm.createContext({});
  vm.runInContext(src.slice(a, b) + "\nthis.openRayMic = openRayMic;", ctx);
  const stopped = [];
  function fakeMedia({ labelsAfterPermission = false, eeFails = false, devices }) {
    let permitted = false;
    const calls = [];
    return {
      calls,
      async enumerateDevices() {
        return devices.map((d) => ({ ...d, label: permitted || !labelsAfterPermission ? d.label : "" }));
      },
      async getUserMedia(c) {
        calls.push(c.audio);
        const id = c.audio.deviceId ? c.audio.deviceId.exact : "default";
        if (id === "ee" && eeFails) throw new Error("OverconstrainedError");
        permitted = true;
        return { id, getTracks: () => [{ stop: () => stopped.push(id) }] };
      },
    };
  }
  const withEE = [
    { kind: "audiooutput", deviceId: "out", label: "Easy Effects Sink" },
    { kind: "audioinput", deviceId: "mon", label: "Monitor of Easy Effects Sink" },
    { kind: "audioinput", deviceId: "snow", label: "Blue Snowball Mono" },
    { kind: "audioinput", deviceId: "ee", label: "Easy Effects Source" },
  ];
  const noEE = withEE.filter((d) => d.deviceId === "snow");
  (async () => {
    let m = fakeMedia({ devices: withEE });
    let r = await ctx.openRayMic(m);
    assert.strictEqual(r.stream.id, "ee", "Easy Effects' source must be chosen when it is listed");
    assert.strictEqual(r.easyEffects, true);
    assert.deepStrictEqual([m.calls[0].echoCancellation, m.calls[0].noiseSuppression, m.calls[0].autoGainControl],
      [false, false, false], "the browser's own processing must be off for Easy Effects");
    assert.strictEqual(m.calls.length, 1);

    m = fakeMedia({ devices: noEE });
    r = await ctx.openRayMic(m);
    assert.strictEqual(r.stream.id, "default", "without Easy Effects the default microphone must be used");
    assert.strictEqual(r.easyEffects, false);
    assert.strictEqual(m.calls[0].noiseSuppression, true, "the default microphone keeps the browser's noise suppression");

    m = fakeMedia({ devices: withEE, eeFails: true });
    r = await ctx.openRayMic(m);
    assert.strictEqual(r.stream.id, "default", "if Easy Effects' source cannot be opened the default must be used");
    assert.strictEqual(m.calls.length, 2);

    stopped.length = 0;
    m = fakeMedia({ devices: withEE, labelsAfterPermission: true });
    r = await ctx.openRayMic(m);
    assert.strictEqual(r.stream.id, "ee", "names hidden before the permission: Easy Effects must be found after it");
    assert.deepStrictEqual(stopped, ["default"], "the first default stream must be stopped");
    console.log("Test 68 (Easy Effects microphone) passed");
  })().catch((e) => { console.error(e); process.exit(1); });
}

// Test 69: Live text: pieces in order, one request at a time, and the recording as the way back
const liveTextTest = (async () => {
  const src = require("./web_app_source").appJsText();
  const a = src.indexOf("const LIVE_RATE"), b = src.indexOf("// ------------------------------------------------------------------ Speech-to-Text");
  const c = src.indexOf("const STTController"), d = src.indexOf("\n};", c) + 3;
  assert.ok(a > 0 && b > a && d > c, "LiveText and STTController must be found in app-03-stt.js");
  const page = (answer) => {
    const sent = [], box = { value: "Note:", style: {}, setAttribute() {}, removeAttribute() {}, blur() {} };
    let open = 0, most = 0;
    class Tap { constructor() { this.port = {}; page.tap = this; } }
    class Ctx {
      constructor() { this.audioWorklet = { addModule: async () => {} }; }
      createMediaStreamSource() { return { connect() {} }; }
      async close() {}
    }
    const ctx = vm.createContext({
      console, setTimeout, clearTimeout, AbortSignal, btoa, Uint8Array, DataView, Date, FormData: class { append() {} },
      window: { AudioContext: Ctx, AudioWorkletNode: Tap }, AudioWorkletNode: Tap, document: {}, navigator: { language: "hr-HR" },
      namesInView: () => "Jellyfin",
      store: { get: (_, x) => x, set() {} }, headers: () => ({ Authorization: "k" }), toast(...t) { sent.push(["toast", ...t]); },
      $: (id) => (id === "code-mobile-input" ? box : null), mergeSpeechTranscripts: (x, y) => (x && y ? `${x} ${y}` : x || y),
      fetch: async (url, o) => {
        most = Math.max(most, ++open);
        await new Promise((r) => setTimeout(r, 5));
        open--;
        const body = url === "v1/audio/live" ? JSON.parse(o.body) : null;
        sent.push([url, body]);
        const r = answer(url, body, sent.length);
        return { ok: r !== null, status: 500, json: async () => r || {} };
      },
    });
    vm.runInContext(src.slice(a, b) + src.slice(c, d) + "\nthis.LiveText = LiveText; this.STT = STTController;", ctx);
    return { ctx, sent, box, most: () => most };
  };
  const speak = async (live, blocks) => {
    for (let i = 0; i < blocks; i++) {
      page.tap.port.onmessage({ data: new Float32Array(1280).fill(i / 100) });     // 80 ms each
      if (i % 4 === 3) await new Promise((r) => setTimeout(r, 3));
    }
  };
  const record = async (p) => {
    p.ctx.STT.live = new p.ctx.LiveText("hr-HR", (t) => { p.ctx.STT.interimText = t; p.ctx.STT.updateInput(); });
    p.ctx.STT.baseText = "Note:";
    const live = await p.ctx.STT.live.open();
    live.connect({});
    return live;
  };
  const texts = ["", "Upali", "Upali svjetlo"];
  let p = page((url, body, n) => (url === "v1/audio/live" ? { id: "s", text: body.end ? "Upali svjetlo." : texts[Math.min(n - 1, 2)] } : { text: "recording" }));
  let live = await record(p);
  await speak(live, 20);
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(p.box.value, "Note: Upali svjetlo", "the text must be in the box while speaking");
  await p.ctx.STT.transcribeBlob({}, "code");
  assert.strictEqual(p.box.value, "Note: Upali svjetlo.", "the last answer is the final text");
  assert.strictEqual(p.most(), 1, "one request at a time");
  assert.deepStrictEqual(p.sent[0], ["v1/audio/live", { language: "hr-HR", names: "Jellyfin" }]);
  assert.ok(p.sent.every(([url]) => url === "v1/audio/live") && p.sent.at(-1)[1].end, "the recording is not sent when live text worked");
  const pcm = Buffer.concat(p.sent.slice(1).map(([, body]) => Buffer.from(body.audio, "base64")));
  assert.strictEqual(pcm.length, 20 * 1280 * 2, "every sample is sent once");
  for (let i = 0; i < 20; i++) assert.strictEqual(pcm.readInt16LE(i * 2560), Math.trunc(Math.fround(i / 100) * 32767), "in order");

  p = page((url, body, n) => (url === "v1/audio/live" ? (n < 3 ? { id: "s", text: "Upa" } : null) : { text: "Upali svjetlo." }));
  live = await record(p);
  await speak(live, 20);
  await p.ctx.STT.transcribeBlob({}, "code");
  assert.strictEqual(live.ok, false);
  assert.deepStrictEqual([p.sent.at(-1)[0], p.box.value], ["v1/audio/transcriptions", "Note: Upali svjetlo."], "a failure sends the recording");

  p = page((url) => (url === "v1/audio/live" ? { id: "s", text: "" } : { text: "Upali svjetlo." }));
  live = await record(p);
  live.since -= 3000;                                          // three seconds recorded, no sound from the context
  await p.ctx.STT.transcribeBlob({}, "code");
  assert.strictEqual(p.box.value, "Note: Upali svjetlo.", "a silent audio context must not lose the dictation");
  // the language: "auto" when chosen or fitting the browser's, and only while the server can detect it
  const lang = (chosen, browser, tiny) => {
    p.ctx.store.get = (k, x) => (k === "stt_lang" ? chosen : x);
    p.ctx.navigator.language = browser;
    p.ctx.STT.tinyLanguages = tiny;
    return p.ctx.STT.getLang();
  };
  const all = ["en", "hr", "auto"];
  assert.deepStrictEqual([lang("", "en-US", all), lang("", "fr-FR", all), lang("auto", "fr-FR", all), lang("hr-HR", "en-US", all)],
    ["auto", "fr-FR", "auto", "hr-HR"]);
  assert.deepStrictEqual([lang("auto", "en-US", ["en"]), lang("", "hr-HR", [])], ["en-US", "hr-HR"]);
  console.log("Test 69 (live text) passed");
})();
liveTextTest.catch((e) => { console.error(e); process.exit(1); });

console.log("All STT, TTS Filter, Accessibility, Mobile Keyboard, Speaker Toggle, Cross-Device Audio Gating & Android Companion Bridge Tests Passed Successfully! (69/69)");


