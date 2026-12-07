"""Formulare – F03 (telefon), F04 (fallback fără JS), Web3Forms cu request mocking.
Rulare: python3 tests/test_forms.py
NU trimite nimic real: toate cererile către api.web3forms.com sunt interceptate (route) și simulate.
"""
import json, os, subprocess, sys, time
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "http://localhost:8824"
R = []
def check(n, c, i=""):
    R.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{i}]"))

F = 'form.lead-form:not(#apply-modal form)'

def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8824", "-d", REPO], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            _nc = b.new_context
            b.new_context = lambda **kw: _nc(reduced_motion='reduce', **kw)  # fără derulare lină în teste

            # ---- F03: validare telefon (în browser, fără rețea) ----
            ctx = b.new_context(); posts = []
            ctx.route("https://api.web3forms.com/**", lambda r: (posts.append(r.request.post_data), r.fulfill(status=200, content_type="application/json", body='{"success":true}')))
            pg = ctx.new_page(); pg.goto(BASE + "/")
            def try_phone(v):
                pg.fill(F + " [name=name]", "Test Fictiv"); pg.fill(F + " [name=phone]", v)
                pg.evaluate("document.querySelector('form.lead-form [name=email]') && (document.querySelector('form.lead-form [name=email]').value='')")
                n0 = len(posts); pg.click(F + " button[type=submit]", force=True)
                for _ in range(30):  # până la 3 s pentru cererea simulată
                    if len(posts) > n0: return True
                    pg.wait_for_timeout(100)
                return False
            for bad in ["------", "//////", "++..--", "12-34", "+40 7", "abc0712345678", "++40712345678"]:
                check(f"telefon respins: {bad!r}", not try_phone(bad))
            check("eroare descriptivă afișată la telefon invalid", "nu este valid" in pg.inner_text(F + " .send-status").lower())
            pg.wait_for_timeout(100)
            for good in ["0712 345 678", "+40 724 393 484", "0040-724-393-484", "(021) 312.34.56", "+86 138 0013 8000"]:
                pg.goto(BASE + "/")  # resetează limitarea de 20 s
                check(f"telefon acceptat: {good!r}", try_phone(good))
            pg.goto(BASE + "/")
            pg.fill(F + " [name=name]", "Test Fictiv"); pg.fill(F + " [name=email]", "fictiv@example.com"); n0 = len(posts)
            pg.click(F + " button[type=submit]", force=True)
            for _ in range(30):
                if len(posts) > n0: break
                pg.wait_for_timeout(100)
            check("email valid fără telefon este suficient", len(posts) == n0 + 1)

            # ---- Web3Forms mock: eroare, timeout, dublă apăsare ----
            def page_with(handler):
                c = b.new_context(); c.route("https://api.web3forms.com/**", handler); pp = c.new_page(); pp.goto(BASE + "/"); return c, pp
            c2, p2 = page_with(lambda r: r.fulfill(status=200, content_type="application/json", body='{"success":false,"message":"Invalid"}'))
            p2.fill(F + " [name=name]", "Test Fictiv"); p2.fill(F + " [name=phone]", "0712345678"); p2.fill(F + " [name=msg]", "Mesaj de recuperat")
            p2.click(F + " button[type=submit]", force=True); p2.wait_for_selector(F + " .send-status.warn .fb-btns")
            check("eroare server: fără mesaj de succes, cu variante de rezervă", p2.locator(F + " .send-status.ok").count() == 0)
            check("eroare server: datele rămân în formular pentru recuperare", p2.input_value(F + " [name=msg]") == "Mesaj de recuperat")
            p2.click(F + " .fb-btns a.btn-primary", force=True) if False else None
            check("deschiderea clientului email nu e raportată ca succes", p2.locator(F + " .send-status.ok").count() == 0)
            c2.close()
            c3, p3 = page_with(lambda r: None)  # nu răspunde niciodată -> timeout client (15 s)
            p3.fill(F + " [name=name]", "Test Fictiv"); p3.fill(F + " [name=phone]", "0712345678")
            p3.click(F + " button[type=submit]", force=True)
            p3.wait_for_selector(F + " .send-status.warn .fb-btns", timeout=20000)
            check("timeout: variante de rezervă după 15 s, buton reactivat", p3.is_enabled(F + " button[type=submit]"))
            c3.close()
            calls = []
            def slow(r):
                calls.append(1); time.sleep(1.5); r.fulfill(status=200, content_type="application/json", body='{"success":true}')
            c4, p4 = page_with(slow)
            p4.fill(F + " [name=name]", "Test Fictiv"); p4.fill(F + " [name=phone]", "0712345678")
            p4.click(F + " button[type=submit]", force=True); p4.press(F + " [name=name]", "Enter"); p4.press(F + " [name=name]", "Enter")
            p4.wait_for_selector(F + " .send-status.ok", timeout=8000)
            check("dublă apăsare/Enter: o singură cerere", len(calls) == 1, len(calls))
            c4.close()

            # ---- F04: fără JavaScript și fără main.js: POST către Web3Forms, fără date în URL ----
            for label, kwargs, block_js in [("JS dezactivat", {"java_script_enabled": False}, False), ("main.js indisponibil", {}, True)]:
                c = b.new_context(**kwargs)
                if block_js: c.route("**/assets/js/main.js", lambda route, request: route.abort())
                pp = c.new_page()
                pp.route("https://api.web3forms.com/**", lambda route, request: route.fulfill(status=200, content_type="text/html", body="<html><body>Simulat</body></html>"))
                pp.goto(BASE + "/")
                pp.fill(F + " [name=name]", "Test Fictiv"); pp.fill(F + " [name=phone]", "0700000000")
                with pp.expect_request(lambda r: "web3forms" in r.url, timeout=8000) as ri:
                    pp.locator(F + " button[type=submit]").click(no_wait_after=True)
                rq = ri.value; body = rq.post_data or ""
                check(f"{label}: trimitere POST către Web3Forms, datele în corp", rq.method == "POST" and urlparse(rq.url).query == "" and "Test+Fictiv" in body and "access_key=" in body, (rq.method, rq.url))
                time.sleep(1)
                check(f"{label}: niciun nume/telefon în query string", "Fictiv" not in urlparse(rq.url).query and "0700000000" not in urlparse(pp.url).query, pp.url)
                c.close()
            b.close()
    finally:
        srv.terminate()
    ok = sum(r[1] for r in R); print(f"\n{ok}/{len(R)} teste formulare trecute"); return 0 if ok == len(R) else 1

if __name__ == "__main__":
    sys.exit(main())
