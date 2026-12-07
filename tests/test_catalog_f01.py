"""F01 – filtrare, paginare și ordonare în catalog, verificate în browser real (Playwright/Chromium)
pe un set de date STABIL (fixture), nu pe datele live.

Rulare (din rădăcina repo-ului):  python3 tests/test_catalog_f01.py
Verifică efectul pentru utilizator: stil calculat + geometrie + navigare cu Tab, nu doar atributul hidden.
"""
import datetime, json, os, shutil, subprocess, sys, tempfile, time
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LUNI = ["", "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
NOW = datetime.datetime.now()
def ro(d): return f"{d.day} {LUNI[d.month]} {d.year} 16:00"

def build_fixture():
    """75 apeluri: 40 „digital” (Digitalizarea IMM), 30 „energie”, 5 cu cuvânt-cheie unic; termene distincte."""
    calls = []
    for i in range(75):
        if i < 40: title, prog = f"Digitalizarea IMM lot {i:02d}", "Programul Creștere Inteligentă, Digitalizare și Instrumente Financiare"
        elif i < 70: title, prog = f"Eficiență energetică clădiri lot {i:02d}", "Programul Dezvoltare Durabilă"
        else: title, prog = f"Apel unicat zetafixture {i:02d}", "Programe Regionale"
        calls.append({"title": title, "url": f"https://oportunitati-ue.gov.ro/apel/fixture-{i:02d}/", "program": prog, "type": "",
                      "status": "Activ", "opened": ro(NOW - datetime.timedelta(days=5)),
                      "deadline": ro(NOW + datetime.timedelta(days=10 + (i * 7) % 75)), "budget": "1.000.000 lei"})
    tmp = tempfile.mkdtemp()
    shutil.copytree(REPO, tmp, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "tests"))
    feed = {"fetchedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "calls": calls}
    json.dump(feed, open(os.path.join(tmp, "robot", "fixture.json"), "w", encoding="utf-8"), ensure_ascii=False)
    r = subprocess.run([sys.executable, "-I", os.path.join(tmp, "robot", "fonduri_robot.py"), "--seed", os.path.join(tmp, "robot", "fixture.json"), "--force"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return tmp

RESULTS = []
def check(name, cond, info=""):
    RESULTS.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{info}]"))

RENDERED = """[...document.querySelectorAll('#calls .call')].filter(c=>{const s=getComputedStyle(c),r=c.getBoundingClientRect();
  return s.display!=='none'&&s.visibility!=='hidden'&&r.height>0&&r.width>0})"""

def main():
    site = build_fixture()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8821", "-d", site], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.goto("http://localhost:8821/fonduri-europene/")
            rendered = lambda: pg.evaluate(RENDERED + ".length")
            total = pg.locator("#calls .call").count()
            check("fixture încărcat (75 carduri în HTML)", total == 75, total)
            check("maximum 30 carduri afișate inițial (geometrie)", rendered() == 30, rendered())
            check("„Afișate 30 din 75” – total separat de afișate", pg.inner_text("#call-shown") == "30" and pg.inner_text("#call-count") == "75", pg.inner_text("#call-status"))
            more = pg.locator(".calls-more button")
            check("butonul „Arată mai multe” vizibil", more.is_visible())
            more.click(); check("următorul lot la click (60)", rendered() == 60, rendered())
            more.click(); check("ultimul lot (75)", rendered() == 75, rendered())
            check("butonul suplimentar ascuns când nu mai sunt rezultate (stil calculat)",
                  pg.evaluate("getComputedStyle(document.querySelector('.calls-more')).display") == "none")
            # căutare relevantă
            pg.fill("#call-search", "zetafixture")
            titles = pg.evaluate(RENDERED + ".map(c=>c.querySelector('.call-t a').textContent)")
            check("căutarea afișează numai rezultatele relevante (5)", len(titles) == 5 and all("zetafixture" in t for t in titles), titles)
            check("contor = 5 găsite", pg.inner_text("#call-count") == "5" and pg.inner_text("#call-shown") == "5")
            # query fără rezultat
            pg.fill("#call-search", "zzzauditfaraapel2026")
            check("query fără rezultat: zero carduri afișate", rendered() == 0, rendered())
            check("query fără rezultat: mesaj gol vizibil", pg.locator(".calls-empty").is_visible())
            check("query fără rezultat: buton suplimentar ascuns", not more.is_visible())
            # Tab nu ajunge în carduri ascunse
            pg.fill("#call-search", "digitalizarea")
            pg.focus("#call-search")
            seen = set()
            for _ in range(140):
                pg.keyboard.press("Tab")
                info = pg.evaluate("(()=>{const a=document.activeElement,c=a&&a.closest('.call');return c?[c.querySelector('.call-t a').textContent,getComputedStyle(c).display]:null})()")
                if info: seen.add(tuple(info))
            check("Tab parcurge doar carduri afișate", seen and all(d != "none" and "Digitalizarea" in t for t, d in seen), list(seen)[:3])
            # resetare
            pg.fill("#call-search", "zzzauditfaraapel2026"); pg.click(".calls-empty [data-clear]")
            check("resetare: revine la 30 din 75", rendered() == 30 and pg.inner_text("#call-count") == "75")
            # filtru + sortare + încărcare suplimentară: ordine corectă
            pg.click('.filters button[data-f="digital"]')
            pg.select_option("#call-sort", "dl-asc")
            more.click()
            dls = pg.evaluate(RENDERED + ".map(c=>+c.dataset.dl)")
            cats = pg.evaluate(RENDERED + ".every(c=>c.dataset.cat.split(' ').includes('digital'))")
            check("filtru+sortare+„mai multe”: 40 afișate, toate digital, termen crescător", len(dls) == 40 and cats and dls == sorted(dls), (len(dls), cats))
            pg.select_option("#call-sort", "dl-desc")
            d2 = pg.evaluate(RENDERED + ".map(c=>+c.dataset.dl)")
            check("schimbarea sortării resetează la primul lot, ordonat descrescător", len(d2) == 30 and d2 == sorted(d2, reverse=True), len(d2))
            # mobil
            pm = b.new_page(viewport={"width": 360, "height": 780}); pm.goto("http://localhost:8821/fonduri-europene/")
            check("mobil 360px: 30 carduri afișate, fără scroll orizontal",
                  pm.evaluate(RENDERED + ".length") == 30 and pm.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            b.close()
    finally:
        srv.terminate(); shutil.rmtree(site, ignore_errors=True)
    ok = sum(r[1] for r in RESULTS); print(f"\n{ok}/{len(RESULTS)} teste F01 trecute"); return 0 if ok == len(RESULTS) else 1

if __name__ == "__main__":
    sys.exit(main())
