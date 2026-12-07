"""Teste automate pentru robotul „Fonduri europene active”.
Rulare:  python3 -m unittest robot/test_fonduri_robot.py -v   (din rădăcina repo-ului)
Testele rulează robotul pe o copie temporară a site-ului, cu date de test (fără rețea).
"""
import datetime, json, os, shutil, subprocess, sys, tempfile, unittest, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("robot", os.path.join(HERE, "fonduri_robot.py"))
robot = importlib.util.module_from_spec(spec); spec.loader.exec_module(robot)

LUNI = ["", "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
def ro(d): return f"{d.day} {LUNI[d.month]} {d.year} 16:00"
NOW = datetime.datetime.now(robot.TZ)

def item(i, **kw):
    c = {"title": f"Apel de test digitalizare IMM nr. {i}", "url": f"https://oportunitati-ue.gov.ro/apel/test-{i}/", "program": "Programul Creștere Inteligentă, Digitalizare și Instrumente Financiare",
         "type": "", "status": "Activ", "opened": ro(NOW - datetime.timedelta(days=10)), "deadline": ro(NOW + datetime.timedelta(days=40)), "budget": "1.000.000 lei"}
    c.update(kw); return c

class Units(unittest.TestCase):
    def test_norm_url_dedup_key(self):
        a = robot.norm_url("https://Oportunitati-UE.gov.ro/apel/x/?utm_source=fb#top")
        b = robot.norm_url("https://oportunitati-ue.gov.ro/apel/x")
        self.assertEqual(a, b)
    def test_ro_date(self):
        ts = robot.ro_date("15 decembrie 2026 16:00")
        d = datetime.datetime.fromtimestamp(ts, robot.TZ)
        self.assertEqual((d.year, d.month, d.day, d.hour), (2026, 12, 15, 16))
        self.assertIsNone(robot.ro_date("în curând"))
    def test_ro_date_without_time_is_end_of_day(self):
        d = datetime.datetime.fromtimestamp(robot.ro_date("1 martie 2027"), robot.TZ)
        self.assertEqual((d.hour, d.minute), (23, 59))
    def test_categorize(self):
        self.assertIn("digital", robot.categorize({"title": "Digitalizarea IMM", "program": "", "type": ""}))
        self.assertIn("sanatate", robot.categorize({"title": "Echipamente pentru spitale", "program": "Programul Sănătate", "type": ""}))
        self.assertEqual(robot.categorize({"title": "Xyz", "program": "", "type": ""}), ["altele"])

class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for name in ("index.html", "sitemap.xml"):
            shutil.copy(os.path.join(REPO, name), self.tmp)
        os.makedirs(os.path.join(self.tmp, "robot")); os.makedirs(os.path.join(self.tmp, "fonduri-europene"))
        shutil.copy(os.path.join(HERE, "fonduri_robot.py"), os.path.join(self.tmp, "robot"))
        shutil.copy(os.path.join(HERE, "template-fonduri.html"), os.path.join(self.tmp, "robot"))
        self.page = os.path.join(self.tmp, "fonduri-europene", "index.html")
        open(self.page, "w", encoding="utf-8").write("PAGINA-VECHE")
    def tearDown(self): shutil.rmtree(self.tmp)
    def run_seed(self, items):
        f = os.path.join(self.tmp, "seed.json"); json.dump(items, open(f, "w", encoding="utf-8"), ensure_ascii=False)
        env = dict(os.environ); env.pop("SITE_EMAIL", None)
        r = subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "robot", "fonduri_robot.py"), "--seed", f], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr); return r

    def test_filters_expired_inactive_duplicates_and_keeps_missing_deadline(self):
        items = [item(i) for i in range(10)]
        items.append(item(1, url="https://oportunitati-ue.gov.ro/apel/test-1"))                 # duplicat (slash final)
        items.append(item(50, deadline=ro(NOW - datetime.timedelta(days=2))))                  # expirat
        items.append(item(51, status="Închis"))                                                # închis
        items.append(item(54, status="Inactiv"))                                               # „Inactiv” conține „activ” – trebuie exclus
        items.append(item(52, deadline=""))                                                    # fără termen pe sursă
        items.append(item(53, title=""))                                                       # câmp obligatoriu lipsă
        self.run_seed(items)
        data = json.load(open(os.path.join(self.tmp, "fonduri-europene", "fonduri.json"), encoding="utf-8"))
        ids = [c["id"] for c in data["calls"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate în feed")
        self.assertEqual(data["count"], 11)
        urls = " ".join(ids)
        self.assertNotIn("test-50", urls); self.assertNotIn("test-51", urls); self.assertNotIn("test-53", urls); self.assertNotIn("test-54", urls)
        c52 = [c for c in data["calls"] if "test-52" in c["id"]][0]
        self.assertIsNone(c52["deadline"]); self.assertEqual(c52["deadlineRaw"], "")
        for k in ("id", "title", "program", "status", "openingDate", "deadline", "timezone", "officialUrl", "source", "fetchedAt", "categories"):
            self.assertIn(k, data["calls"][0])
        html = open(self.page, encoding="utf-8").read()
        self.assertIn("nespecificat pe sursă", html)
        self.assertIn("Termen limită depunere", html); self.assertIn("Data deschiderii", html)
        self.assertNotIn("__SITE_EMAIL__", html)
        self.assertIn('data-apply', html)
        self.assertEqual(html.count('class="call"'), 11)

    def test_keeps_last_known_good_when_source_too_small(self):
        self.run_seed([item(i) for i in range(3)])
        self.assertEqual(open(self.page, encoding="utf-8").read(), "PAGINA-VECHE")

    def test_source_outage_keeps_page(self):
        self.run_seed([])
        self.assertEqual(open(self.page, encoding="utf-8").read(), "PAGINA-VECHE")

    def test_feed_object_uses_fetched_at_for_freshness(self):
        feed = {"fetchedAt": "2026-11-20T06:30:00+02:00", "pages": 1, "calls": [item(i) for i in range(9)]}
        self.run_seed(feed)
        data = json.load(open(os.path.join(self.tmp, "fonduri-europene", "fonduri.json"), encoding="utf-8"))
        self.assertTrue(data["fetchedAt"].startswith("2026-11-20T06:30"))
        self.assertIn("20 noiembrie 2026, ora 06:30", open(self.page, encoding="utf-8").read())

    def test_html_is_escaped(self):
        items = [item(i) for i in range(9)] + [item(99, title='Apel <script>alert(1)</script> „ăîșț”')]
        self.run_seed(items)
        html = open(self.page, encoding="utf-8").read()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("„ăîșț”", html)

class DataModel(unittest.TestCase):
    """F02/D01 – clasificare din câmpuri oficiale, conflicte, date lipsă, indisponibilitate, volum."""
    def setUp(self):
        self.e2e = EndToEnd(); self.e2e.setUp()
    def tearDown(self): self.e2e.tearDown()
    def data(self): return json.load(open(os.path.join(self.e2e.tmp, "fonduri-europene", "fonduri.json"), encoding="utf-8"))

    def test_official_beneficiaries_add_public_without_removing_energy(self):
        it = [item(i) for i in range(9)]
        it.append(item(60, title="Sprijin pentru eficiență energetică – patrimoniu cultural rural", program="Programe Regionale",
                       details={"beneficiaries": ["Autoritate publică locală", "UAT rural"], "domains": ["Dezvoltare urbană"], "zones": ["Dolj", "Gorj"]}))
        self.e2e.run_seed(it)
        c = [x for x in self.data()["calls"] if "test-60" in x["id"]][0]
        self.assertIn("public", c["categories"]); self.assertIn("energie", c["categories"])
        self.assertEqual(c["beneficiaryTypes"], ["public"]); self.assertEqual(c["regions"], ["svo"])
        self.assertEqual(c["verification"], "Date confirmate din fișa oficială a apelului.")

    def test_no_eligibility_inferred_from_description_words(self):
        # cuvântul „autorități” într-o descriere NU este un câmp oficial de beneficiari
        it = [item(i) for i in range(9)] + [item(61, title="Digitalizare IMM", details={"objective": "colaborare cu autorități publice"})]
        self.e2e.run_seed(it)
        c = [x for x in self.data()["calls"] if "test-61" in x["id"]][0]
        self.assertEqual(c["beneficiaryTypes"], [])

    def test_identical_titles_with_different_deadlines_are_flagged_not_merged(self):
        a = item(70, title="ȘCOLI PENTRU VIITOR – ITI VALEA JIULUI", deadline="29 ianuarie 2099 00:00")
        b = item(71, title="Școli pentru viitor – ITI Valea Jiului", deadline="29 ianuarie 2099 16:00")
        self.e2e.run_seed([item(i) for i in range(9)] + [a, b])
        d = self.data(); vj = [x for x in d["calls"] if "test-70" in x["id"] or "test-71" in x["id"]]
        self.assertEqual(len(vj), 2, "fișele nu trebuie unite după titlu")
        self.assertTrue(all(x["conflictWith"] for x in vj)); self.assertEqual(d["conflicts"], 2)
        html = open(self.e2e.page, encoding="utf-8").read()
        self.assertIn("altă fișă cu același titlu și termen diferit", html)

    def test_missing_deadline_is_unknown_not_expired_nor_open(self):
        self.e2e.run_seed([item(i) for i in range(9)] + [item(72, deadline="")])
        c = [x for x in self.data()["calls"] if "test-72" in x["id"]][0]
        self.assertIsNone(c["deadline"]); self.assertEqual(c["deadlinePrecision"], "necunoscută")
        self.assertIn("de verificat", c["verification"])

    def test_date_only_precision_is_marked(self):
        self.e2e.run_seed([item(i) for i in range(9)] + [item(73, deadline="15 martie 2099")])
        c = [x for x in self.data()["calls"] if "test-73" in x["id"]][0]
        self.assertEqual(c["deadlinePrecision"], "zi")
        self.assertIn("(doar data, fără oră)", open(self.e2e.page, encoding="utf-8").read())

    def test_unusual_volume_drop_keeps_last_known_good(self):
        self.e2e.run_seed([item(i) for i in range(40)])
        good = open(self.e2e.page, encoding="utf-8").read(); stamp = self.data()["fetchedAt"]
        self.e2e.run_seed({"fetchedAt": "2099-01-01T00:00:00+00:00", "calls": [item(i) for i in range(10)]})
        self.assertEqual(open(self.e2e.page, encoding="utf-8").read(), good, "pagina validă trebuie păstrată")
        self.assertEqual(self.data()["fetchedAt"], stamp, "timestampul de succes nu se actualizează la o încercare respinsă")

    def test_source_outage_does_not_touch_timestamp(self):
        self.e2e.run_seed([item(i) for i in range(12)]); stamp = self.data()["fetchedAt"]
        self.e2e.run_seed({"fetchedAt": "2099-01-01T00:00:00+00:00", "calls": []})
        self.assertEqual(self.data()["fetchedAt"], stamp)

    def test_call_code_extraction(self):
        self.assertEqual(robot.call_code({"title": "PRNV/2026/131.I/1 – Sprijin STEP", "url": "https://oportunitati-ue.gov.ro/apel/x/"}), "PRNV/2026/131.I/1")
        self.assertEqual(robot.call_code({"title": "Rețele doctorale", "url": "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/topic-details/horizon-msca-2026-dn-01"}), "HORIZON-MSCA-2026-DN-01")
        self.assertEqual(robot.call_code({"title": "Sprijin pentru familii monoparentale", "url": "https://oportunitati-ue.gov.ro/apel/y/"}), "")

if __name__ == "__main__":
    unittest.main(verbosity=2)
