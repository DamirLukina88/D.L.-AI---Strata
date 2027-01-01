// tools/test_web_voice.js - dictation and voice in the web app: the page's own code (app-02-tts.js, app-03-stt.js,
// codeSend of app-05-code.js and the cube of rayface.js) with a microphone, a recorder and a server made up here.
// Run: node tools/test_web_voice.js
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const WEB = path.join(__dirname, "..", "serve", "web");
const read = (file) => fs.readFileSync(path.join(WEB, file), "utf8");
const between = (text, from, to) => text.slice(text.indexOf(from), text.indexOf(to, text.indexOf(from)));
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** A page with a text box and a microphone button.  `log` says what it did. */
function openPage({settings = {}, devices = [], opens = 5, refused = "", writes = 5, heard = "what time is it", fails = false} = {}) {
  const log = {opened: 0, tracks: [], sent: [], toasts: []};
  const element = () => ({value: "", style: {}, scrollHeight: 20, on: {}, classList: {toggle() {}}, setAttribute() {}, removeAttribute() {},
    querySelector: () => null, blur() {}, addEventListener(type, run) { this.on[type] = run; }});
  const box = element(), button = element();
  const page = {
    console, setTimeout, clearTimeout, setInterval, clearInterval, AbortSignal, log, box, button,
    store: {get: (key, otherwise) => settings[key] ?? otherwise, set: (key, value) => { settings[key] = value; }},
    $: (id) => ({"code-mobile-input": box, "code-mobile-mic-btn": button})[id] || null,
    toast: (...words) => log.toasts.push(words[1]), headers: () => ({}), SPRITE: "",
    document: {activeElement: null, addEventListener() {}},
    navigator: {language: "en-US", userAgent: "test", mediaDevices: {
      enumerateDevices: async () => devices,
      async getUserMedia() {
        log.opened++;
        await wait(opens);
        if (refused) throw Object.assign(new Error("refused"), {name: refused});
        const track = {on: true, stop() { this.on = false; }};
        log.tracks.push(track);
        return {getTracks: () => [track]};
      },
    }},
    MediaRecorder: class {
      static isTypeSupported() { return true; }
      constructor() { this.state = "inactive"; }
      start() { this.state = "recording"; }
      stop() { this.state = "inactive"; this.ondataavailable({data: {size: 9000}}); setTimeout(() => this.onstop()); }
    },
    Blob: class { constructor(parts) { this.size = parts.reduce((sum, part) => sum + part.size, 0); } },
    FormData: class { append() {} },
    async fetch() {
      await wait(writes);
      return fails ? {ok: false, status: 500, json: async () => ({})} : {ok: true, json: async () => ({text: heard})};
    },
    // what codeSend needs of the rest of the page
    code: {state: {busy: false}}, modelUnloaded: false, codeSpeechEnd() {}, codeFeed: () => null,
    async codeOp(_, message) { await wait(5); log.sent.push(message); return {}; },
    TTSController: {speaking: false, isSpeakToggleOn: () => false, willAutoSpeak: () => false},
  };
  page.window = page;
  vm.createContext(page);
  const merge = between(read("app-02-tts.js"), "function mergeSpeechTranscripts", "\n}\n") + "\n}\n";
  const send = between(read("app-05-code.js"), "// Whether a message was spoken", "\nfunction openCodeSession");
  vm.runInContext(`${merge}\n${read("app-03-stt.js")}\n${send}\nthis.stt = STTController; this.wasSpoken = wasSpoken; this.openRayMic = openRayMic; this.conversationNames = conversationNames;`, page);
  page.stt.autoSend = Boolean(settings.stt_auto_send);
  page.stt.hasWhisper = true;
  page.stt.bindDualMode(button, "code");
  return page;
}
const event = () => ({button: 0, preventDefault() {}});
const press = (page) => page.button.on.pointerdown(event());
const release = (page) => page.button.on.pointerup(event());
const tap = (page) => { press(page); release(page); page.button.on.click(event()); };
const microphones = (page) => page.log.tracks.filter((track) => track.on).length;
const sent = (page) => JSON.parse(JSON.stringify(page.log.sent));

const tests = {
  async "a tap starts it, and the next one ends it with the text"() {
    const page = openPage();
    page.box.value = "Hey Ray,";
    tap(page);
    await wait(30);
    assert.deepStrictEqual([page.stt.isRecording, microphones(page)], [true, 1]);
    tap(page);
    await wait(40);
    assert.deepStrictEqual([page.box.value, page.stt.isRecording, microphones(page)], ["Hey Ray, what time is it", false, 0]);
    assert.deepStrictEqual(sent(page), []);
  },

  async "a second tap while the microphone opens: one microphone, and it goes off again"() {
    const page = openPage({opens: 40});
    tap(page);
    await wait(10);
    tap(page);
    await wait(80);
    assert.deepStrictEqual([page.log.opened, microphones(page), page.stt.isRecording], [1, 0, false]);
    tap(page);                                          // and it can be used again
    await wait(80);
    assert.deepStrictEqual([microphones(page), page.stt.isRecording], [1, true]);
  },

  async "held and let go before the microphone was open: it goes off again"() {
    const page = openPage({opens: 120});
    press(page);
    await wait(430);                                    // 400 ms make it a hold
    release(page);
    await wait(160);
    assert.deepStrictEqual([page.log.opened, microphones(page), page.stt.isRecording], [1, 0, false]);
  },

  async "held while the last words are written: they still arrive"() {
    const page = openPage({writes: 700});
    tap(page);
    await wait(20);
    tap(page);
    await wait(20);
    press(page);
    await wait(430);
    release(page);
    await wait(320);
    assert.deepStrictEqual([page.log.opened, microphones(page), page.box.value], [1, 0, "what time is it"]);
  },

  async "Send while he listens: the whole message, once"() {
    for (const automatic of [false, true]) {
      const page = openPage({settings: {stt_auto_send: automatic}});
      page.box.value = "Hey Ray,";
      tap(page);
      await wait(20);
      page.codeSend();
      assert.deepStrictEqual(sent(page), []);
      await wait(60);
      assert.deepStrictEqual(sent(page), [{text: "Hey Ray, what time is it", voice: true}]);
      assert.deepStrictEqual([page.box.value, microphones(page)], ["", 0]);
    }
  },

  async "Send while the microphone opens: what was typed goes at once"() {
    const page = openPage({opens: 40});
    page.box.value = "Hello";
    tap(page);
    await wait(10);
    page.codeSend();
    await wait(80);
    assert.deepStrictEqual(sent(page), [{text: "Hello"}]);
    assert.deepStrictEqual([page.box.value, microphones(page)], ["", 0]);
  },

  async "Send while he listens, and the last words are lost: nothing goes"() {
    const page = openPage({fails: true});
    page.box.value = "Turn off";
    tap(page);
    await wait(20);
    page.codeSend();
    await wait(60);
    assert.deepStrictEqual([sent(page), page.box.value, page.log.toasts], [[], "Turn off", ["Transcription error"]]);
    page.codeSend();                                    // the user wants it all the same
    await wait(20);
    assert.deepStrictEqual(sent(page), [{text: "Turn off"}]);
  },

  async "a no to the microphone counts for every microphone"() {
    const devices = [{kind: "audioinput", label: "Easy Effects Source", deviceId: "ee"}];
    for (const [refused, times] of [["NotAllowedError", 1], ["NotFoundError", 2]]) {
      const page = openPage({devices, refused});
      await assert.rejects(page.openRayMic(page.navigator.mediaDevices));
      assert.strictEqual(page.log.opened, times, refused);
    }
  },

  async "words that may be names, from the newest messages"() {
    const {conversationNames} = openPage();
    const names = (...texts) => conversationNames(texts);
    assert.strictEqual(names("The film is on Jellyfin, or ask Mikrotik. Then we go to Graz."), "Jellyfin Mikrotik Graz");
    assert.strictEqual(names("Turn it off. Please open SolidCraft and my_Folder2 or the PC."), "SolidCraft");
    assert.strictEqual(names("we use Hyprland", "is Hyprland or Jellyfin on"), "Hyprland Jellyfin");
    assert.strictEqual(names(...Array.from({length: 13}, (_, n) => n ? "nothing" : "in Tuchlauben")), "");
  },

  async "a corrected question was still spoken, another one was not"() {
    const {wasSpoken} = openPage();
    assert.ok(wasSpoken("What is the weather like in Split today?", "what is the feather like in Split today"));
    assert.ok(wasSpoken("what is the weather", "what is the weather like in Split today"));
    assert.ok(wasSpoken("Hey Ray, what time is it in Tokyo?", "what time is it"));
    assert.ok(!wasSpoken("explain binary search trees", "tell me a joke"));
    assert.ok(!wasSpoken("yes", "tell me a joke"));
  },

  async "Stop while the browser switches its sound on: he stays quiet"() {
    let started = 0, wake = null;
    const node = () => ({connect() {}, delayTime: {}, playbackRate: {}, start() { started += this.buffer.voice ? 1 : 0; }, stop() {}});
    const page = {
      console, setTimeout, clearTimeout, setInterval, clearInterval, document: {}, navigator: {}, SPRITE: "", headers: () => ({}), toast() {},
      store: {get: (_, otherwise) => otherwise}, $: () => null,
      fetch: async () => ({ok: true, arrayBuffer: async () => new ArrayBuffer(8)}),
      AudioContext: class {
        state = "suspended";
        resume() { return new Promise((done) => { wake = () => { this.state = "running"; done(); }; }); }
        decodeAudioData = async () => ({duration: 1, voice: true});
        createAnalyser = node; createDelay = node; createBufferSource = node; createBuffer = () => ({});
      },
    };
    page.window = page;
    vm.createContext(page);
    vm.runInContext(`${read("app-02-tts.js")}\nthis.tts = TTSController;`, page);
    page.tts.serverTTS = {available: true};
    for (const stopped of [true, false]) {
      page.tts.speakText("Hello there.");
      page.tts.audioCtx.state = "suspended";
      await wait(10);
      if (stopped) page.tts.stop();
      wake();
      await wait(10);
      assert.strictEqual(started, stopped ? 0 : 1);
    }
    page.tts.stop();
  },

  async "the cube keeps the colours of a turn in the pause after it"() {
    const part = between(read("rayface.js"), "const CUBE_COLS", "\n\n  // a notepad on his lap");
    const {CUBE, cube} = new Function("COLS", "blank", "pop", "hands", `${part}\nreturn {CUBE, cube};`)(
      46, () => ({prop: new Map(), overlay: []}), () => 1, () => {});
    const all = cube.core[0][1];
    const at = (seconds) => JSON.stringify([...cube.frame({name: "turns", p: seconds / all}).prop]);
    let time = 0;
    CUBE.gaps.forEach((gap, turn) => {
      time += CUBE.turn;
      assert.strictEqual(at(time + gap / 2), at(time - 0.01), `turn ${turn + 1}`);
      time += gap;
    });
  },
};

(async () => {
  console.log("Dictation and voice in the web app:");
  for (const [name, run] of Object.entries(tests)) {
    await run();
    console.log(`  ok ${name}`);
  }
})().catch((problem) => { console.error(problem); process.exit(1); });
