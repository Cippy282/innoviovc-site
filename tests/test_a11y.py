"""Accesibilitate și mobil – F05 și verificări de layout. Rulare: python3 tests/test_a11y.py
Folosește axe-core dacă există în /tmp/node_modules/axe-core (npm i axe-core). Un rezultat automat bun NU certifică WCAG 2.2 AA.
"""
import os, subprocess, sys, time, json
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "http://localhost:8828"
PAGES = ["/", "/en/", "/zh/", "/fonduri-europene/", "/politica-de-confidentialitate/", "/venture-capital-private-equity.html",
         "/due-diligence-financiar.html", "/en/venture-capital-private-equity.html", "/en/financial-due-diligence.html",
         "/zh/venture-capital.html", "/zh/due-diligence.html", "/404.html"]
R = []
def check(n, c, i=""):
    R.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{i}]"))

def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8828", "-d", REPO], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            # ---- meniu mobil: toate traseele de închidere ----
            pg = b.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce"); pg.goto(BASE + "/")
            tg = pg.locator(".nav-toggle"); exp = lambda: tg.get_attribute("aria-expanded"); opened = lambda: pg.evaluate("document.querySelector('.nav').classList.contains('open')")
            check("meniu: aria-controls către #main-nav existent", tg.get_attribute("aria-controls") == "main-nav" and pg.locator("#main-nav").count() == 1)
            tg.click(); check("meniu: deschidere → open + aria-expanded=true", opened() and exp() == "true")
            pg.locator(".nav a").first.click(); check("meniu: selectarea unui link → închis + aria-expanded=false", not opened() and exp() == "false", exp())
            tg.click(); pg.keyboard.press("Escape")
            check("meniu: Escape → închis, aria-expanded=false, focus pe buton", not opened() and exp() == "false" and pg.evaluate("document.activeElement.classList.contains('nav-toggle')"))
            tg.click(); pg.mouse.click(5, 600)
            check("meniu: click în afara lui → închis + aria-expanded=false", not opened() and exp() == "false")
            tg.click(); pg.set_viewport_size({"width": 1280, "height": 844}); pg.wait_for_timeout(200)
            check("meniu: trecere la desktop → stare resetată (aria-expanded=false)", not opened() and exp() == "false")
            # ---- buton închidere modal: nume accesibil localizat ----
            names = {"/": "Închide fereastra", "/en/": "Close dialog", "/zh/": "关闭对话框", "/fonduri-europene/": "Închide fereastra"}
            for u, nm in names.items():
                pg.goto(BASE + u)
                check(f"modal {u}: buton închidere cu nume localizat „{nm}”", pg.get_attribute("#apply-modal .modal-close", "aria-label") == nm)
            # ---- fundal inert cât modalul e deschis ----
            pg.goto(BASE + "/fonduri-europene/"); pg.locator("#calls [data-apply]").first.click()
            check("modal: fundalul (header/main/footer) e inert", pg.evaluate("[...document.querySelectorAll('body > header, body > main, body > footer')].every(e=>e.inert)"))
            outside = 0
            for _ in range(25):
                pg.keyboard.press("Tab")
                if not pg.evaluate("document.getElementById('apply-modal').contains(document.activeElement)"): outside += 1
            check("modal: Tab nu iese din dialog", outside == 0, outside)
            pg.keyboard.press("Escape")
            check("modal: după închidere fundalul nu mai e inert, focus revine la declanșator",
                  pg.evaluate("![...document.querySelectorAll('body > header, body > main, body > footer')].some(e=>e.inert)") and pg.evaluate("!!document.activeElement.closest('.call')"))
            pg.locator("#calls [data-apply]").first.click(); pg.click("#apply-modal [data-send=email]")
            check("modal: erorile sunt anunțate (role=status/aria-live) și legate de câmp (aria-describedby)",
                  pg.evaluate("(()=>{const s=document.querySelector('#apply-modal .send-status');const i=document.querySelector('#apply-modal [aria-invalid=true]');return !!s&&(s.getAttribute('role')==='status'||s.getAttribute('aria-live'))&&!!i&&!!document.getElementById(i.getAttribute('aria-describedby'))})()"))
            # ---- reflow / viewporturi / zoom 200% ----
            for w in (320, 360, 390, 768, 1440):
                pv = b.new_page(viewport={"width": w, "height": 800})
                bad = []
                for u in PAGES:
                    pv.goto(BASE + u)
                    if not pv.evaluate("document.documentElement.scrollWidth<=innerWidth+1"): bad.append(u)
                check(f"{w}px: fără scroll orizontal pe toate cele 12 pagini", not bad, bad)
                pv.close()
            pz = b.new_page(viewport={"width": 640, "height": 400}, device_scale_factor=2)  # ≈ zoom 200% pe un ecran de 1280×800
            bad = [u for u in PAGES if (pz.goto(BASE + u) or True) and not pz.evaluate("document.documentElement.scrollWidth<=innerWidth+1")]
            check("zoom 200% (640 px CSS): reflow fără scroll orizontal", not bad, bad)
            # ---- bara fixă nu acoperă câmpurile focalizate (mobil, tastatură) ----
            pm = b.new_page(viewport={"width": 360, "height": 640}, reduced_motion="reduce"); pm.goto(BASE + "/")
            pm.focus("form.lead-form:not(#apply-modal form) [name=name]")
            covered = []
            for _ in range(10):
                info = pm.evaluate("""(()=>{const a=document.activeElement;if(!a||!a.closest('form'))return null;const r=a.getBoundingClientRect();
                  const e=document.elementFromPoint(r.left+Math.min(10,r.width/2),r.top+r.height/2);return [a.name||a.textContent.trim().slice(0,20), !!e&&(e===a||a.contains(e)||e.closest('label')===a.closest('label'))]})()""")
                if info and not info[1]: covered.append(info[0])
                pm.keyboard.press("Tab")
            check("360px: niciun câmp/buton focalizat al formularului nu e acoperit de bara fixă sau antet", not covered, covered)
            # ---- prefers-reduced-motion ----
            pr = b.new_page(reduced_motion="reduce"); pr.goto(BASE + "/")
            check("prefers-reduced-motion: tranzițiile dezactivate", pr.evaluate("getComputedStyle(document.querySelector('.btn')).transitionDuration") in ("0s", "0s, 0s"))
            # ---- axe-core ----
            axe_path = "/tmp/node_modules/axe-core/axe.min.js"
            if os.path.exists(axe_path):
                axe = open(axe_path).read(); viol = {}
                for vw in (1280, 375):
                    ctx = b.new_context(viewport={"width": vw, "height": 900}, bypass_csp=True); pa = ctx.new_page()
                    for u in PAGES:
                        pa.goto(BASE + u); pa.add_script_tag(content=axe)
                        r = pa.evaluate("axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}})")
                        # Excepție documentată: „target-size” când ținta e doar ACOPERITĂ PARȚIAL de bara fixă de contact
                        # în poziția curentă de derulare (după derulare ajunge în zona liberă; vezi scroll-padding). Orice alt motiv rămâne eșec.
                        # „target-size” pe ținte din afara ecranului: content-visibility:auto amână layoutul cardurilor, deci axe
                        # măsoară geometrie neexistentă. Reverificăm fiecare țintă DUPĂ ce e adusă în vizor; doar eșecurile reale rămân.
                        def real(x):
                            if x["id"] != "target-size": return True
                            for n in x["nodes"]:
                                sel = n["target"][0]
                                pa.evaluate("s=>{const e=document.querySelector(s);e&&e.scrollIntoView({block:'center'})}", sel); pa.wait_for_timeout(150)
                                rr = pa.evaluate("s=>axe.run(document.querySelector(s),{runOnly:['target-size']}).then(r=>r.violations.length)", sel)
                                if rr: return True
                            return False
                        v = [(x["id"], x["impact"], len(x["nodes"])) for x in r["violations"] if real(x)]
                        if v: viol[f"{vw} {u}"] = v
                    ctx.close()
                check("axe-core WCAG A/AA: 0 încălcări pe 12 pagini × 2 lățimi", not viol, json.dumps(viol)[:500])
            else:
                print("SKIP axe-core (lipsă /tmp/node_modules/axe-core)")
            b.close()
    finally:
        srv.terminate()
    ok = sum(r[1] for r in R); print(f"\n{ok}/{len(R)} teste accesibilitate trecute"); return 0 if ok == len(R) else 1

if __name__ == "__main__":
    sys.exit(main())
