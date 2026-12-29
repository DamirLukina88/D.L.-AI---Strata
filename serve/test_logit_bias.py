import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request

from serve.logit_bias import engine_key, normalize, validate_request
from serve.server import ByteTokenizer, MockEngine, Service, StrataEngine, serve
from serve.frontend import ChatTemplate


class LogitBias(unittest.TestCase):
    def test_forms_and_transport(self):
        self.assertEqual(normalize({"7": -100, "9": 2.5}, 10), normalize([[7, False], [9, 2.5]], 10))
        self.assertEqual(engine_key([[9, 2.5], [7, False]]), " logit_bias=7:-100,9:2.5")
        self.assertEqual(StrataEngine.sampling_keys({"logit_bias": {"7": -100}}), " logit_bias=7:-100")
        for value in [None, {}, []]:
            self.assertEqual(engine_key(value), "")

    def test_invalid(self):
        bad = [True, 1, "x", [1], [[1]], [[1, 0, 2]], {"-1": 0}, {"1.0": 0}, {"10": 0},
               {"1": False}, [[1, True]], [[1.0, 0]], [[True, 0]], [[1, 0], ["1", 2]],
               {"1": 101}, {"1": -101}, {"1": float('nan')}, {"1": float('inf')}, {"1": 10**1000}]
        for value in bad:
            with self.subTest(value=str(value)[:50]), self.assertRaises(ValueError):
                normalize(value, 10)
        with self.assertRaises(ValueError):
            normalize({str(i): -100 for i in range(10)}, 10)

    def test_large_list(self):
        entries = [[i, False] for i in range(103215)]
        self.assertEqual(len(normalize(entries, 248320)), 103215)
        self.assertEqual(engine_key(entries).count(':-100'), 103215)

    def test_capability_and_batch(self):
        for engine in [SimpleNamespace(info={}), SimpleNamespace(info={'logit_bias': 1}, batch=2)]:
            with self.assertRaises(ValueError):
                validate_request({'logit_bias': {'1': -100}}, engine, 10)
            self.assertEqual(validate_request({}, engine, 10), {})
        self.assertEqual(validate_request({'logit_bias': {'1': -100}}, SimpleNamespace(info={'logit_bias': 1}), 10), {1: -100})

    def test_http_rejects_before_stream(self):
        tok = ByteTokenizer()
        engine = MockEngine(tok, 'ok', max_context=4096)
        service = Service(engine, tok, ChatTemplate(Path(__file__).parent/'chat_template.jinja'))
        httpd = serve(service, port=0)
        try:
            for bias in [True, {'1': -100}, [[1, True]]]:
                data = json.dumps({'messages': [{'role': 'user', 'content': 'hi'}], 'max_tokens': 2,
                                   'stream': True, 'logit_bias': bias}).encode()
                req = urllib.request.Request(f'http://127.0.0.1:{httpd.server_address[1]}/v1/chat/completions',
                                             data=data, headers={'Content-Type': 'application/json'})
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(req, timeout=10)
                with caught.exception as response:
                    self.assertEqual(response.code, 400)
                    self.assertIn('logit_bias', json.loads(response.read())['error']['message'])
        finally:
            httpd.shutdown()
            httpd.server_close()


class RecordingBiasEngine(MockEngine):
    """MockEngine like a bias-supporting CUDA/HIP build (its INFO says so) that records every sampling dict the
    server hands it."""

    def __init__(self, tok):
        super().__init__(tok, '</think>\n\nok', max_context=4096)
        self.info = {"logit_bias": 1}
        self.split_engine = False
        self.samplings = []

    def generate(self, ids, max_new, sampling, cancel, embeddings=None):
        self.samplings.append(dict(sampling or {}))
        yield from super().generate(ids, max_new, sampling, cancel, embeddings)


class SpecialTokTokenizer(ByteTokenizer):
    """A ByteTokenizer that knows its specials' ids and its vocabulary size, like the pack's tokenizer does
    (`special_tokens = {"<tool_call>": 248058}`): what Service.tool_call_ban_ids reads."""

    def __init__(self, specials, n_vocab=1000):
        self.special_tokens = dict(specials)
        self.tokens = list(range(n_vocab))


class BanCallOpener(unittest.TestCase):
    """#8649 / #7546: tool_choice "none" keeps the tools in the prompt and bans the dialect's opener token instead:
    the server injects {tid: -100} into the engine's sampling when the engine supports logit_bias, merges it over the
    caller's own, and injects nothing on an engine that has no logit_bias or runs split/standalone engines."""
    TOOL = [{"type": "function", "function": {"name": "search", "description": "search the web",
                                               "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]
    TID = 900

    def setUp(self):
        self.tok = SpecialTokTokenizer({"<tool_call>": self.TID})
        self.engine = RecordingBiasEngine(self.tok)
        self.svc = Service(self.engine, self.tok, ChatTemplate(Path(__file__).parent / 'chat_template.jinja'))
        self.httpd = serve(self.svc, port=0)
        self.base = f'http://127.0.0.1:{self.httpd.server_address[1]}'

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def messages_body(self, **extra):
        return {"model": "m", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                "tools": [{"name": "search", "description": "search",
                           "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}], **extra}

    def responses_body(self, **extra):
        return {"model": "m", "input": "hi", "max_output_tokens": 8, "tools":
                [{"type": "function", "name": "search", "parameters": {"type": "object", "properties": {
                    "q": {"type": "string"}}}}], **extra}

    def test_ban_injected_on_all_three_routes(self):
        for label, path, body in (
                ("chat", "/v1/chat/completions", {"model": "m", "max_tokens": 8, "tool_choice": "none",
                                                  "messages": [{"role": "user", "content": "hi"}], "tools": self.TOOL}),
                ("messages", "/v1/messages", self.messages_body(tool_choice={"type": "none"})),
                ("responses", "/v1/responses", self.responses_body(tool_choice="none"))):
            with self.subTest(route=label):
                self.engine.samplings = []
                s, b = self.post(path, body)
                self.assertEqual(s, 200, b)
                self.assertEqual(self.engine.samplings[-1].get("logit_bias"), {self.TID: -100.0})

    def test_merged_with_the_caller_bias_without_touching_the_request(self):
        req = {"max_tokens": 8, "tool_choice": "none", "logit_bias": {"5": 2.0}}
        sampling = dict(req)
        list(self.svc.run([1, 2, 3], False, None, 8, sampling, threading.Event(), parse_tools=False))
        self.assertEqual(self.engine.samplings[-1]["logit_bias"], {5: 2.0, self.TID: -100.0})
        self.assertEqual(sampling.get("logit_bias"), {"5": 2.0})          # the caller's dict is never mutated

    def test_not_injected_without_capability_or_with_auto(self):
        flags = ("split_engine", "q4s_engine", "hy4_engine", "inkling_engine", "batch")
        for label, engine_kw, body_kw in (
                ("no logit_bias in INFO", {"info": {}}, {"tool_choice": "none"}),
                ("split engine", {"info": {"logit_bias": 1}, "split_engine": True}, {"tool_choice": "none"}),
                ("q4s standalone engine", {"info": {"logit_bias": 1}, "q4s_engine": True}, {"tool_choice": "none"}),
                ("hy4 standalone engine", {"info": {"logit_bias": 1}, "hy4_engine": True}, {"tool_choice": "none"}),
                ("inkling standalone engine", {"info": {"logit_bias": 1}, "inkling_engine": True}, {"tool_choice": "none"}),
                ("batched engine", {"info": {"logit_bias": 1}, "batch": 2}, {"tool_choice": "none"}),   # this fork's: validate_request refuses a bias with --batch
                ("tool_choice auto", {"info": {"logit_bias": 1}}, {"tool_choice": "auto"})):
            with self.subTest(case=label):
                for k, v in engine_kw.items():
                    setattr(self.engine, k, v)
                try:
                    self.engine.samplings = []
                    s, b = self.post("/v1/chat/completions", {"model": "m", "max_tokens": 8,
                                                              "messages": [{"role": "user", "content": "hi"}],
                                                              "tools": self.TOOL, **body_kw})
                    self.assertEqual(s, 200, b)
                    self.assertNotIn("logit_bias", self.engine.samplings[-1])
                finally:
                    self.engine.info = {"logit_bias": 1}
                    for flag in flags:
                        setattr(self.engine, flag, False)

    def test_no_ban_ids_without_special_token_map(self):
        tok = ByteTokenizer()                                   # specials are a list there: "<" is ordinary text
        plain = Service(MockEngine(tok, 'ok', max_context=4096), tok, ChatTemplate(Path(__file__).parent / 'chat_template.jinja'))
        self.assertEqual(plain.tool_call_ban_ids(), ())
        self.assertEqual(self.svc.tool_call_ban_ids(), (self.TID,))


class CallerBiasEdges(unittest.TestCase):
    """#8649 / #7546 edges of the injected ban: list-form caller bias merges with its list unmutated, caller boost
    of the opener loses to -100, bool in specials map bans nothing rather than token id 1, and a one-token vocabulary
    skips the ban instead of silencing the only token."""

    TID = 900

    def setUp(self):
        self.tok = SpecialTokTokenizer({"<tool_call>": self.TID})
        self.engine = RecordingBiasEngine(self.tok)
        self.svc = Service(self.engine, self.tok, ChatTemplate(Path(__file__).parent / 'chat_template.jinja'))

    def drive(self, sampling):
        return list(self.svc.run([1, 2, 3], False, None, 8, sampling, threading.Event(), parse_tools=False))

    def test_bool_special_must_not_ban_token_one(self):
        tok = SpecialTokTokenizer({"<tool_call>": True})        # a {tag: present} map, not a {tag: id} map
        svc = Service(RecordingBiasEngine(tok), tok, ChatTemplate(Path(__file__).parent / 'chat_template.jinja'))
        self.assertEqual(svc.tool_call_ban_ids(), ())           # True is an int subclass - it must not ban token 1

    def test_list_form_caller_bias_merged_and_not_mutated(self):
        original = [[5, 2.0]]
        self.drive({"logit_bias": original, "reasoning_budget_tokens": None})
        self.assertEqual(self.engine.samplings[-1]["logit_bias"], {5: 2.0, self.TID: -100.0})
        self.assertEqual(original, [[5, 2.0]])                  # the caller's list is never mutated
        self.assertEqual(self.engine.samplings[-1]["reasoning_budget_tokens"], None)

    def test_caller_boosting_the_opener_is_overridden(self):
        self.drive({"logit_bias": {"900": 5.0}})
        self.assertEqual(self.engine.samplings[-1]["logit_bias"], {self.TID: -100.0})   # the ban wins

    def test_banning_the_only_token_is_skipped_not_raised(self):
        tok = SpecialTokTokenizer({"<tool_call>": 0}, n_vocab=1)
        engine = RecordingBiasEngine(tok)
        svc = Service(engine, tok, ChatTemplate(Path(__file__).parent / 'chat_template.jinja'))
        self.assertEqual(svc.tool_call_ban_ids(), (0,))
        list(svc.run([1, 2, 3], False, None, 8, {}, threading.Event(), parse_tools=False))
        self.assertNotIn("logit_bias", engine.samplings[-1])    # no raise, no silencing of the one-token vocabulary
