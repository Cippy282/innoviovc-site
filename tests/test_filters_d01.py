"""D01 – filtrele „Tip beneficiar” și „Zonă” (din câmpurile oficiale) pe catalogul generat."""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R = []
def check(n, c, i=""): R.append(c); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{i}]"))
VIS = "[...document.querySelectorAll('#calls .call')].filter(c=>getComputedStyle(c).display!=='none')"
srv = subprocess.Popen([sys.executable, "-m", "http.server", "8823", "-d", REPO], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        pg.goto("http://localhost:8823/fonduri-europene/", wait_until="networkidle")
        total = pg.evaluate("document.querySelectorAll('#calls .call').length")
        exp_pub = pg.evaluate("document.querySelectorAll('#calls .call[data-ben~=\"public\"]').length")
        pg.select_option("#f-ben", "public")
        vis = pg.evaluate(VIS + ".map(c=>c.dataset.ben)")
        check("beneficiar=public: doar fișe cu „public” în câmpul oficial", vis and all("public" in v.split() for v in vis), vis[:3])
        check("contorul găsite = numărul fișelor „public”", pg.inner_text("#call-count") == str(exp_pub), (pg.inner_text("#call-count"), exp_pub))
        pg.select_option("#f-reg", "svo")
        vis = pg.evaluate(VIS + ".map(c=>[c.dataset.ben,c.dataset.reg])")
        check("beneficiar+zonă: intersecție corectă", vis and all("public" in a.split() and "svo" in r.split() for a, r in vis), vis[:3])
        check("fișa patrimoniu cultural (Sud-Vest Oltenia, public) apare", pg.evaluate("[...document.querySelectorAll('#calls .call')].some(c=>getComputedStyle(c).display!=='none'&&/patrimoniu/i.test(c.textContent))"))
        pg.select_option("#f-ben", ""); pg.select_option("#f-reg", "")
        check("resetare filtre: revine la toate", pg.inner_text("#call-count") == str(total), pg.inner_text("#call-count"))
        check("fișele ITI Valea Jiului au avertisment de conflict", pg.evaluate("[...document.querySelectorAll('.call')].filter(c=>/valea jiului/i.test(c.textContent)&&c.querySelector('.verif.warn')).length") >= 2)
        check("nota de proveniență este afișată", "fără termen în sursă" in pg.inner_text(".data-note"))
        b.close()
finally:
    srv.terminate()
print(f"\n{sum(R)}/{len(R)} teste filtre D01 trecute"); sys.exit(0 if all(R) else 1)
