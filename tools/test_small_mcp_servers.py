"""Small MCP servers: Europe PMC (calls its REST API itself since 2026-12-08); Modern Web Guidance ran `npx -y modern-web-guidance@latest` (whatever npm
published next, unreviewed, on every call).

    python -m unittest tools.test_small_mcp_servers   (from the repo root, with tools/ on PYTHONPATH)
"""
import json
import sys
import urllib.error
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import croatia_live_mcp  # noqa: E402
import europepmc_mcp  # noqa: E402
import minipaint_mcp  # noqa: E402
import print3d_mcp  # noqa: E402
import pubchem_mcp  # noqa: E402
import rfc_mcp  # noqa: E402
import zagreb_mcp  # noqa: E402
import modernweb_mcp  # noqa: E402


class SmallMcpServers(unittest.TestCase):
    # Europe PMC (2026-12-08): the server called a script from an Antigravity plugin that was renamed and then
    # uninstalled, so every call failed; it now calls the public REST API itself.
    def test_europepmc_search_lists_ids_and_which_have_full_text(self):
        hit = {"title": "A paper", "authorString": "Doe J.", "journalTitle": "J", "pubYear": "2024", "pmid": "1",
               "pmcid": "PMC9", "doi": "10.1/x", "isOpenAccess": "Y", "abstractText": "<b>Short</b> abstract."}
        body = json.dumps({"hitCount": 1, "resultList": {"result": [hit]}}).encode()
        with mock.patch.object(europepmc_mcp, "_get", return_value=body) as get:
            out = europepmc_mcp.search("moe")
        self.assertEqual(get.call_args[0][0], "search")
        self.assertIn("PMCID PMC9", out)
        self.assertIn("open access, full text with europepmc_fulltext", out)
        self.assertIn("Short abstract.", out)
        self.assertNotIn("import subprocess", (Path(__file__).resolve().parent / "europepmc_mcp.py").read_text(encoding="utf-8"))

    def test_europepmc_fulltext_reads_the_xml(self):
        xml = (b"<article><front><article-title>T</article-title><abstract><p>Abs.</p></abstract></front><body>"
               b"<sec><title>Intro</title><p>Body text.</p></sec></body></article>")
        with mock.patch.object(europepmc_mcp, "_get", return_value=xml):
            out = europepmc_mcp.fulltext("3531190")
        self.assertTrue(out.startswith("## T (PMC3531190)"))
        self.assertIn("### Intro\nBody text.", out)
        self.assertIn("must look like", europepmc_mcp.fulltext("abc"))

    def test_europepmc_outage_says_not_to_retry(self):
        down = urllib.error.HTTPError("u", 503, "x", {}, None)
        with mock.patch.object(europepmc_mcp.urllib.request, "urlopen", side_effect=down), \
                mock.patch.object(europepmc_mcp.time, "sleep"):
            out = europepmc_mcp.search("moe")
        self.assertIn("Do not retry it", out)
        gone = urllib.error.HTTPError("u", 404, "x", {}, None)
        with mock.patch.object(europepmc_mcp, "_get", side_effect=gone):
            self.assertIn("no open-access full text", europepmc_mcp.fulltext("PMC1"))

    def test_modern_web_guidance_is_pinned(self):
        self.assertRegex(modernweb_mcp.MWG_PACKAGE, r"^modern-web-guidance@\d+\.\d+\.\d+$")
        src = (Path(__file__).resolve().parent / "modernweb_mcp.py").read_text(encoding="utf-8")
        self.assertNotIn("modern-web-guidance@latest\"", src)



def _resp(body: bytes):
    r = mock.MagicMock()
    r.read.side_effect = lambda *a: body
    r.__enter__.return_value = r
    return r


class ToolAudit20261208(unittest.TestCase):
    """The 2026-12-08 audit of every tool Ray can call: answers that were wrong or empty."""

    def test_rfc_title_words_are_searched_not_stripped_to_digits(self):
        seen = []
        docs = {"objects": [{"rfc_number": 7540, "title": "Hypertext Transfer Protocol Version 2 (HTTP/2)",
                             "std_level": "/api/v1/name/stdlevelname/ps/"},
                            {"rfc_number": 9113, "title": "HTTP/2", "std_level": "/api/v1/name/stdlevelname/ps/"}]}

        def fake(req, timeout=0):
            seen.append(req.full_url)
            return _resp(json.dumps(docs).encode())
        with mock.patch.object(rfc_mcp.urllib.request, "urlopen", fake):
            out = rfc_mcp.fetch_rfc("HTTP/2")
        self.assertNotIn("rfc2.txt", " ".join(seen))
        self.assertIn("datatracker.ietf.org/api", seen[0])
        self.assertLess(out.index("RFC 9113"), out.index("RFC 7540"))       # newest first
        for n in ("9113", "RFC 9113", "rfc-9113", " RFC9113 "):
            self.assertEqual(rfc_mcp.NUMBER.fullmatch(n).group(1), "9113")
        self.assertIsNone(rfc_mcp.NUMBER.fullmatch("HTTP/2"))

    def test_gcode_bullet_lines_are_found(self):
        doc = (b"## G-Code commands\n\n- Get extruder temperature: `M105`\n"
               b"- Set extruder temperature: `M104 [T<index>] [S<temperature>]`\n"
               b"- Set extruder temperature and wait: `M109 [T<index>] S<temperature>`\n"
               b"  - Note: M109 always waits\n\n## Additional Commands\n")
        with mock.patch.object(print3d_mcp.urllib.request, "urlopen", return_value=_resp(doc)):
            out = print3d_mcp.lookup_gcode("m109")
        self.assertIn("Set extruder temperature and wait", out)
        self.assertIn("always waits", out)
        self.assertNotIn("M104 [T", out)

    def test_pubchem_reads_smiles_under_its_new_name(self):
        body = {"PropertyTable": {"Properties": [{"CID": 2519, "SMILES": "CN1C=NC2=C1C(=O)N(C(=O)N2C)C"}]}}
        with mock.patch.object(pubchem_mcp.urllib.request, "urlopen", return_value=_resp(json.dumps(body).encode())):
            self.assertIn("`CN1C=NC2=C1C(=O)N(C(=O)N2C)C`", pubchem_mcp.lookup_compound("caffeine"))

    def test_minipaint_brand_and_name_and_techniques(self):
        paints = [{"id": "citadel-mephiston-red", "brand": "Citadel", "range": "Citadel Base", "name": "Mephiston Red",
                   "rgb": "#960C09", "lab": [30, 50, 40]},
                  {"id": "vallejo-plasma-red", "brand": "Vallejo", "range": "Xpress", "name": "Plasma Red",
                   "rgb": "#A52822", "lab": [35, 50, 35]}]
        with mock.patch.object(minipaint_mcp, "PAINTS", paints):
            self.assertIn("Mephiston Red", minipaint_mcp.convert_paint("Citadel Mephiston Red").splitlines()[0])
        for asked, heading in (("pin wash", "Pin Wash"), ("washing", "## Washing"), ("drybrushing", "Drybrush"),
                               ("glaze", "Glazing"), ("slap chop", "Slapchop")):
            self.assertIn(heading, minipaint_mcp.technique_guide(asked).splitlines()[0], asked)

    def test_bajs_uses_the_direct_host_and_folds_diacritics(self):
        places = [{"name": "TREŠNJEVAČKI TRG", "bikes": 3, "free_racks": 2, "lat": 45.80, "lng": 15.95},
                  {"name": "VLAŠKA UL.", "bikes": 5, "free_racks": 1, "lat": 45.8135, "lng": 15.9790}]
        body = json.dumps({"countries": [{"cities": [{"places": places}]}]}).encode()
        seen = []

        def fake(req, timeout=0):
            seen.append(req.full_url)
            return _resp(body)
        with mock.patch.object(zagreb_mcp.urllib.request, "urlopen", fake):
            self.assertIn("TREŠNJEVAČKI TRG:** 3", zagreb_mcp.get_bajs_bikes("tresnjevacki trg"))
            with mock.patch.object(zagreb_mcp, "_geocode_zagreb", return_value=(45.8131, 15.9772, "Trg bana")):
                near = zagreb_mcp.get_bajs_bikes("Trg bana Jelačića")
        self.assertTrue(seen[0].startswith("https://maps2.nextbike.net/"))
        self.assertIn("najbliže postaje", near)
        self.assertLess(near.index("VLAŠKA"), near.index("TREŠNJEVAČKI"))

    def test_hnb_gives_todays_list_and_names_tomorrows(self):
        def row(day, rate):
            return [{"valuta": "USD", "datum_primjene": day, "srednji_tecaj": rate, "kupovni_tecaj": "1",
                     "prodajni_tecaj": "1"}]
        asked = []

        def fake(day=""):
            asked.append(day)
            return row(day or "2026-12-09", "1,084600" if not day else "1,086500")
        fixed = croatia_live_mcp.datetime.datetime(2026, 12, 8, 20, 0)
        with mock.patch.object(croatia_live_mcp, "_hnb_list", fake), \
                mock.patch.object(croatia_live_mcp.datetime, "datetime", mock.Mock(now=lambda tz=None: fixed)):
            out = croatia_live_mcp.get_hnb_fx("USD")
        self.assertEqual(asked[0], "2026-12-08")
        self.assertIn("**Datum primjene:** 2026-12-08", out)
        self.assertIn("1.0865 USD", out)
        self.assertIn("Sutrašnja lista (2026-12-09)", out)


if __name__ == "__main__":
    unittest.main()
