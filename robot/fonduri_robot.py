#!/usr/bin/env python3
"""
INNOVIO VC – Robot „Fonduri europene active” (versiunea GitHub Actions)
Preia apelurile ACTIVE de pe https://oportunitati-ue.gov.ro și regenerează:
  fonduri-europene/index.html, fonduri-europene/fonduri.json,
  secțiunea <!--FONDURI-START-->…<!--FONDURI-END--> din index.html, lastmod în sitemap.xml.
Rulează zilnic, automat, prin .github/workflows/fonduri.yml (independent de Claude).

Test local:  python robot/fonduri_robot.py --seed robot/seed.json
             python robot/fonduri_robot.py --source-file pagina.html --dry-run
Variabile de mediu: SITE_EMAIL (adresa pentru „Solicită consultanță”).
"""
import argparse, html, json, os, re, sys, time, datetime, urllib.request, urllib.parse
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TZ = ZoneInfo("Europe/Bucharest")
CFG = {
    "source_list": "https://oportunitati-ue.gov.ro/apeluri/?_sfm_status=activ&sf_paged={}",
    "max_pages": 45, "delay": 0.7, "min_items": 8, "teaser_count": 6,
    "email": os.environ.get("SITE_EMAIL", "").strip(),  # gol => se preia adresa din mailto-ul paginii index.html (sursă unică)
    "whatsapp": "40724393484", "site_url": "https://www.innoviovc.com",
}
if not CFG["email"]:
    try:
        _m = re.search(r'href="mailto:([^"?]+@[^"?]+)', open(os.path.join(ROOT, "index.html"), encoding="utf-8").read())
        CFG["email"] = _m.group(1) if _m else ""
    except OSError:
        pass
UA = "Mozilla/5.0 (compatible; INNOVIOVC-FundingBot/1.0; +https://www.innoviovc.com)"

def norm_url(u):
    """Cheie de deduplicare: schemă+host lowercase, fără parametri de tracking, fragment sau slash final."""
    try:
        pu = urllib.parse.urlsplit((u or "").strip())
        q = [(k, v) for k, v in urllib.parse.parse_qsl(pu.query) if not k.lower().startswith(("utm_", "fbclid", "gclid"))]
        return urllib.parse.urlunsplit((pu.scheme.lower() or "https", pu.netloc.lower(), pu.path.rstrip("/") or "/", urllib.parse.urlencode(q), ""))
    except Exception:
        return (u or "").strip().lower()
def iso(ts): return datetime.datetime.fromtimestamp(ts, TZ).isoformat(timespec="minutes") if ts else None
def log(m): print(f"[{datetime.datetime.now(TZ):%Y-%m-%d %H:%M:%S}] {m}", flush=True)
def clean(s): return re.sub(r"\s+", " ", html.unescape(s or "")).strip()
def h(s): return html.escape(s or "", quote=True)
def cut(s, n):
    if len(s) <= n: return s
    t = re.sub(r"\s+\S*$", "", s[:n]); return t.rstrip(" ,.;–-") + "…"

# ---------- parsare (fără dependențe externe) ----------
class ListParser(HTMLParser):
    """Extrage <div class="item"> … <h4><a href>titlu</a></h4> … <div class="item-meta"><div><p class="label">X</p><p>val</p></div>…"""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self.stack, self.cur = [], [], None
        self.in_h4 = self.in_a = False; self.col = None; self.p = None; self.meta_depth = None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs); cls = " " + (a.get("class") or "") + " "
        if tag == "div":
            self.stack.append(cls)
            if " item " in cls and self.cur is None:
                self.cur = {"title": "", "url": "", "meta": {}, "depth": len(self.stack)}
            elif self.cur is not None and "item-meta" in cls:
                self.meta_depth = len(self.stack)
            elif self.cur is not None and self.meta_depth and len(self.stack) == self.meta_depth + 1:
                self.col = {"label": "", "vals": []}
        elif self.cur is not None:
            if tag == "h4": self.in_h4 = True
            elif tag == "a" and self.in_h4 and not self.cur["url"]:
                self.in_a = True; self.cur["url"] = (a.get("href") or "").strip()
            elif tag == "p" and self.col is not None:
                self.p = {"label": "label" in cls, "text": ""}
    def handle_endtag(self, tag):
        if tag == "div" and self.stack:
            depth = len(self.stack); self.stack.pop()
            if self.col is not None and self.meta_depth and depth == self.meta_depth + 1:
                if self.col["label"]: self.cur["meta"][self.col["label"]] = " / ".join(v for v in self.col["vals"] if v)
                self.col = None
            elif self.meta_depth and depth == self.meta_depth: self.meta_depth = None
            elif self.cur is not None and depth == self.cur["depth"]:
                if self.cur["title"] and self.cur["url"]: self.items.append(self.cur)
                self.cur = None
        elif tag == "h4": self.in_h4 = False
        elif tag == "a": self.in_a = False
        elif tag == "p" and self.p is not None and self.col is not None:
            t = clean(self.p["text"])
            if self.p["label"]: self.col["label"] = t
            elif t: self.col["vals"].append(t)
            self.p = None
    def handle_data(self, d):
        if self.cur is None: return
        if self.in_a: self.cur["title"] += d
        if self.p is not None: self.p["text"] += d

def parse_list(page_html):
    p = ListParser(); p.feed(page_html); out = []
    for it in p.items:
        m = it["meta"]; url = it["url"]
        if not url.startswith("http"): url = "https://oportunitati-ue.gov.ro/" + url.lstrip("/")
        out.append({"title": clean(it["title"]), "url": url,
            "program": m.get("Program de finanţare") or m.get("Program de finanțare") or "",
            "status": m.get("Status", ""), "opened": m.get("Data deschiderii", ""), "deadline": m.get("Data limită", ""),
            "budget": m.get("Buget național") or m.get("Buget") or m.get("Buget total") or "",
            "type": m.get("Tipul de acţiune") or m.get("Tipul de acțiune") or ""})
    return out

def http_get(url):
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ro-RO,ro;q=0.9", "Accept": "text/html"})
            with urllib.request.urlopen(req, timeout=60) as r: return r.read().decode("utf-8", "replace")
        except Exception as e:
            log(f"Încercarea {i+1} eșuată pentru {url}: {e}"); time.sleep(2 * (i + 1))
    return None

LUNI = {"ianuarie":1,"februarie":2,"martie":3,"aprilie":4,"mai":5,"iunie":6,"iulie":7,"august":8,"septembrie":9,"octombrie":10,"noiembrie":11,"decembrie":12}
def ro_date(s):
    m = re.search(r"(\d{1,2})\s+([a-zăâîșşțţ]+)\s+(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", (s or "").lower())
    if not m or m.group(2) not in LUNI: return None
    hh = int(m.group(4)) if m.group(4) else 23; mm = int(m.group(5)) if m.group(5) else 59
    return datetime.datetime(int(m.group(3)), LUNI[m.group(2)], int(m.group(1)), hh, mm, tzinfo=TZ).timestamp()

RULES = {
 "imm": ["imm", "innov", "întreprinder", "intreprinder", "startup", "start-up", "inova", "competitiv", "parcuri industriale", "accelerator", "scale up", "step", "antreprenor", "piaţa unică", "piața unică", "eco-tech", "investiţii interregionale", "investiții interregionale", "instrumente financiare"],
 "digital": ["digital", " tic ", "tic-", "cibernet", "inteligență artificială", "inteligenta artificiala", " ai ", "ai4", "llm", " date ", "software", "cloud", "quantum", "photon"],
 "energie": ["energ", "fotovolt", "climat", "hidrogen", "regenerabil", "mediu", "ocean", "eco", "verde", "decarbon", "tranziție justă", "tranzitie justa", "agro", "agri"],
 "sanatate": ["sănăt", "sanat", "medic", "clinic", "spital", "terapi", "îngrijire", "ingrijire", "amr", "cardiovascular", "genic"],
 "educatie": ["educa", "învăț", "invat", "școl", "scoal", "universit", "burs", "erasmus", "formare", "student", "master", "diplome", "primii"],
 "cercetare": ["cercet", "pilonul", "orizont", "horizon", "erc", "eic", "research", "demonstrarea conceptului", "proof of concept"],
 "social": ["social", "incluziune", "vârstnic", "varstnic", "dizabil", "ocupare", "cetăţeni", "cetățeni", "egalitate", "victime", "tineret"],
 "public": ["infrastruct", "transport", "frontier", "administra", "autorități", "autoritati", "poliţi", "poliți", "consular", " iti ", "municip", "vize"],
}
def categorize(c):
    t = " " + (c["title"] + " " + c["program"] + " " + c["type"]).lower().replace("o europă inovatoare", "orizont").replace("o europa inovatoare", "orizont") + " "
    cats = {k for k, words in RULES.items() if any(w in t for w in words)} | official_cats(c)
    return sorted(cats) or ["altele"]
# ---------- clasificare din câmpurile OFICIALE ale fișei (Beneficiari eligibili, Domenii, Zone) ----------
# Nu deducem eligibilitatea din cuvinte găsite în descriere: folosim doar câmpurile structurate ale portalului.
BEN_RULES = {  # tip beneficiar -> fragmente din valorile câmpului „Beneficiari eligibili”
 "public": ["autoritate publică", "autoritate publica", "uat", "instituții publice", "institutii publice", "instituţia prefectului", "consiliul județean",
            "consiliul judetean", "minister", "agenți", "agenţia", "agenția", "agentia", "direcţia generală", "direcția generală", "direcția națională",
            "inspectorat", "primări", "organisme de drept public", "administra", "curtea de conturi", "serviciul de telecomunica", "romsilva",
            "asociaţii de dezvoltare intercomunitară", "organisme intermediare", "am ", "entități publice", "unități sanitare publice", "spitalul"],
 "imm": ["imm", "microîntreprinder", "întreprinderi mici", "intreprinderi mici", "start-up", "spin-off", "întreprinderi nou", "întreprinderi individuale",
         "pfa", "persoana fizică autorizată", "companii", "horeca", "întreprinderi cu activitatea", "întreprinderi mari", "societate cooperativă", "cooperativa agricolă", "societate agricolă", "ferme", "apicultori"],
 "ong": ["ong", "asociații și organizații", "organizație non-guvernamentală", "asociaţii profesionale", "organizaţie patronală", "organizaţii sindicale", "unitate de cult", "furnizori de servicii sociale"],
 "cercetare": ["cercetare", "cercetători", "academia română", "universitar", "institut național de cercetare"],
 "educatie": ["învățământ", "invatamant", "inspectorat școlar", "casele corpului didactic", "centre de formare", "centrul judeţean de resurse"],
}
BEN2CAT = {"public": "public", "imm": "imm", "cercetare": "cercetare", "educatie": "educatie", "ong": "social"}
DOM2CAT = {"infrastructură": "public", "administrație publică": "public", "dezvoltare urbană": "public", "transport": "public", "afaceri interne": "public",
           "cercetare": "cercetare", "inovare": "cercetare", "social": "social", "ocupare": "social", "mediu": "energie", "energie": "energie",
           "eficiență energetică": "energie", "antreprenoriat": "imm", "competitivitate": "imm", "comerț": "imm", "turism": "imm", "industrie": "imm",
           "educație": "educatie", "formare profesională": "educatie", "sănătate": "sanatate", "digitalizare": "digital", "agricultură": "energie", "dezvoltare rurala": "public"}
REGIONS = {"bi": "București-Ilfov", "centru": "Centru", "ne": "Nord-Est", "nv": "Nord-Vest", "sm": "Sud-Muntenia", "se": "Sud-Est", "svo": "Sud-Vest Oltenia",
           "vest": "Vest", "national": "Acoperire națională", "transfrontalier": "Transfrontalier", "ue": "UE – gestionat de Comisia Europeană"}
_JUD = {"bi": ["bucurești", "ilfov"], "centru": ["alba", "brașov", "covasna", "harghita", "mureș", "sibiu", "făgăraș", "moții"],
        "ne": ["bacău", "botoșani", "iași", "neamț", "suceava", "vaslui"], "nv": ["bihor", "bistrița", "cluj", "maramureș", "satu mare", "sălaj"],
        "sm": ["argeș", "călărași", "dâmbovița", "giurgiu", "ialomița", "prahova", "teleorman", "muntenia"], "se": ["brăila", "buzău", "constanța", "galați", "tulcea", "vrancea"],
        "svo": ["dolj", "gorj", "mehedinți", "olt", "vâlcea", "oltenia"], "vest": ["arad", "caraș", "hunedoara", "timiș", "deva", "reșița", "valea jiului"]}
def regions_for(c):
    if "oportunitati-ue.gov.ro" not in c.get("url", ""): return ["ue"]
    d = c.get("details") or {}
    txt = " | ".join(d.get("zones", [])).lower()
    prog = (c.get("program", "") + " " + d.get("programs", "")).lower()
    out = []
    if "națională" in txt or "nationala" in txt: out.append("national")
    if "transfrontalier" in txt: out.append("transfrontalier")
    for k, words in _JUD.items():
        if any(w in txt for w in words) or ("regiunea " + REGIONS[k].lower().replace("sud-muntenia", "sud – muntenia")) in txt: out.append(k)
    if not out and "regional" in prog:
        for k, words in _JUD.items():
            if REGIONS[k].lower().replace("-", " ") in prog.replace("-", " ") or any(w in prog for w in words if len(w) > 5): out.append(k)
    return sorted(set(out))
def beneficiary_types(c):
    vals = [v.lower() for v in (c.get("details") or {}).get("beneficiaries", [])]
    return sorted({k for k, frags in BEN_RULES.items() if any(f in v for v in vals for f in frags)})
def official_cats(c):
    d = c.get("details") or {}
    cats = {BEN2CAT[b] for b in beneficiary_types(c) if b in BEN2CAT}
    cats |= {DOM2CAT[x.lower()] for x in d.get("domains", []) if x.lower() in DOM2CAT}
    return cats
def call_code(c):
    """Cod oficial: id-ul topicului pentru apelurile Comisiei; altfel prefixul codificat din titlu (ex. PRNV/2026/131.I/1). Fără ghicit."""
    u = c.get("url", "")
    m = re.search(r"/topic-details/([A-Za-z0-9._-]+)", u)
    if m: return m.group(1).upper()
    head = re.split(r"\s[–-]\s", c.get("title", ""), maxsplit=1)[0].strip().rstrip("/").strip()
    if "/" in head and re.search(r"\d", head) and len(head) <= 48 and re.match(r"^[A-Z]", head): return head
    return ""
def date_precision(raw): return "minut" if re.search(r"\d{1,2}:\d{2}", raw or "") else ("zi" if raw else "necunoscută")
def norm_title(t): return re.sub(r"[^a-z0-9ăâîșțşţ]+", " ", (t or "").lower()).strip()

def tag_for(c):
    p = c["program"]; parts = p.split(" / ")
    if "Regional" in p: return cut(parts[-1], 34)
    if "Redresare" in p or "PNRR" in c["title"]: return "PNRR"
    if "Pilonul" in p: return "Orizont Europa"
    return cut(parts[-1] or "Apel de finanțare", 34)

def card(c, teaser=False):
    E, WA = CFG["email"], CFG["whatsapp"]
    title = cut(c["title"], 190)
    days = int((c["deadline_ts"] - time.time()) // 86400) if c["deadline_ts"] else None
    urgent = days is not None and days <= 14
    tag = ("Termen: " + ("azi" if days <= 0 else "mâine" if days == 1 else f"{days} zile")) if urgent else tag_for(c)
    if c.get("upcoming"): tag = "Se deschide: " + cut(c.get("opened", ""), 24); urgent = False
    msg = f"Bună ziua, doresc o ofertă de consultanță pentru apelul „{cut(title, 120)}” {c['url']}"
    q = urllib.parse.quote
    mailto = f"mailto:{E}"            # JS deschide formularul cu apelul pre-completat (titlu + link oficial)
    wa = f"https://wa.me/{WA}"         # JS adaugă mesajul cu titlul și linkul apelului la click
    dl = ""
    if c["program"]: dl += f"<dt>Program</dt><dd>{h(cut(c['program'], 90))}</dd>"
    if c["opened"]: dl += f"<dt>Data deschiderii</dt><dd>{h(c['opened'])}</dd>"
    if c["deadline"]: dl += f"<dt>Termen limită depunere</dt><dd>{h(c['deadline'])}{' <small>(doar data, fără oră)</small>' if c.get('dl_prec') == 'zi' else ''}</dd>"
    else: dl += "<dt>Termen limită depunere</dt><dd>nespecificat pe sursă – de verificat în ghidul oficial</dd>"
    det = c.get("details") or {}
    if c.get("code"): dl += f"<dt>Cod apel</dt><dd>{h(c['code'])}</dd>"
    if det.get("beneficiaries"): dl += f"<dt>Beneficiari eligibili</dt><dd>{h(cut(', '.join(det['beneficiaries']), 140))}</dd>"
    if c.get("reg") and c["reg"] != ["ue"]: dl += f"<dt>Zonă</dt><dd>{h(cut(', '.join(REGIONS[r] for r in c['reg']), 90))}</dd>"
    if det.get("budgetEU"): dl += f"<dt>Buget total apel (UE)</dt><dd>{h(det['budgetEU'])}</dd>"
    elif c["budget"]: dl += f"<dt>Buget total apel (național)</dt><dd>{h(c['budget'])}</dd>"
    src = "Detalii oficiale" if c["domestic"] else "Portal Comisia Europeană"
    hl = "h3" if teaser else "h2"
    notes = f'<p class="verif">{h(c.get("verify", ""))}</p>' if c.get("verify") else ""
    if c.get("conflict"): notes += f'<p class="verif warn">Atenție: pe portal există altă fișă cu același titlu și termen diferit ({h(", ".join(c["conflict"]))}). Verificați ghidul oficial.</p>'
    return (f'<article class="call" data-cat="{h(" ".join(c["cats"]))}" data-ben="{h(" ".join(c.get("ben", [])))}" data-reg="{h(" ".join(c.get("reg", [])))}" data-dl="{int(c["deadline_ts"]) if c["deadline_ts"] else ""}" data-op="{int(c["opened_ts"]) if c["opened_ts"] else ""}"><span class="tag{" urgent" if urgent else ""}">{h(tag)}</span>'
            f'<{hl} class="call-t"><a href="{h(c["url"])}" target="_blank" rel="noopener nofollow">{h(title)}</a></{hl}>'
            f'<dl>{dl}</dl>{notes}<div class="actions"><a class="btn btn-primary btn-sm" href="{h(mailto)}" data-apply data-call="{h(title)}">Solicită consultanță</a>'
            f'<a class="btn btn-wa btn-sm" href="{h(wa)}" data-wa-call target="_blank" rel="noopener" aria-label="Cere ofertă pe WhatsApp pentru acest apel">WhatsApp</a>'
            f'<a class="src" href="{h(c["url"])}" target="_blank" rel="noopener nofollow">{src} ↗</a></div></article>')

def write(path, data):
    p = os.path.join(ROOT, path); os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"; open(tmp, "w", encoding="utf-8").write(data); os.replace(tmp, p)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--seed"); ap.add_argument("--source-file"); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    fetched_at = None
    if a.seed:
        items = json.load(open(a.seed, encoding="utf-8"))
        if isinstance(items, dict):  # feed.json încărcat de agentul zilnic: {"fetchedAt": ISO, "pages": n, "calls": [...]}
            fetched_at = items.get("fetchedAt"); items = items.get("calls", [])
        log(f"Mod seed: {len(items)} apeluri (preluate: {fetched_at or 'necunoscut'})")
    elif a.source_file: items = parse_list(open(a.source_file, encoding="utf-8").read()); log(f"Mod fișier: {len(items)} apeluri")
    else:
        items, first = [], None
        for p in range(1, CFG["max_pages"] + 1):
            page = http_get(CFG["source_list"].format(p))
            if page is None: break
            got = parse_list(page)
            if not got: break
            if p > 1 and got[0]["url"] == first: break
            if p == 1: first = got[0]["url"]
            items += got; time.sleep(CFG["delay"])
        log(f"Preluate de pe sursă: {len(items)} apeluri")
        feed = os.path.join(ROOT, "robot", "feed.json")
        if not items and os.path.exists(feed):
            # Portalul blochează serverele GitHub: folosim feed-ul încărcat de agentul zilnic, doar dacă e proaspăt (< 72 h)
            try:
                fd = json.load(open(feed, encoding="utf-8"))
                age = time.time() - datetime.datetime.fromisoformat(fd["fetchedAt"].replace("Z", "+00:00")).timestamp()
                if age < 72 * 3600:
                    items, fetched_at = fd.get("calls", []), fd["fetchedAt"]; log(f"Folosesc robot/feed.json ({len(items)} apeluri, vechime {age/3600:.1f} h)")
                else:
                    log(f"ALERTĂ: robot/feed.json are {age/3600:.0f} h – date expirate, păstrez pagina existentă.")
            except (ValueError, KeyError, OSError) as e:
                log(f"robot/feed.json invalid: {e}")

    now, seen, calls = time.time(), set(), []
    for c in items:
        if not c.get("url") or not c.get("title"): continue
        k = norm_url(c["url"])
        if k in seen: continue
        seen.add(k)
        if c.get("status") and c["status"].strip().lower() not in ("activ", "active", "deschis"): continue  # atenție: „Inactiv” conține „activ”
        dl = ro_date(c["deadline"]) if c.get("deadline") else None
        if dl is not None and dl < now: continue
        c["deadline_ts"] = dl; c["opened_ts"] = ro_date(c["opened"]) if c.get("opened") else None
        c["cats"] = categorize(c); c["domestic"] = "oportunitati-ue.gov.ro" in c["url"]
        c["id"] = k
        c["ben"], c["reg"], c["code"] = beneficiary_types(c), regions_for(c), call_code(c)
        c["dl_prec"], c["op_prec"] = date_precision(c.get("deadline")), date_precision(c.get("opened"))
        c["upcoming"] = bool(c["opened_ts"] and c["opened_ts"] > now)
        if not c.get("deadline"): c["verify"] = "Status preluat de la sursă; termen lipsă – de verificat."
        elif not c["domestic"]: c["verify"] = "Date preluate din lista portalului (apel gestionat de Comisia Europeană)."
        elif c.get("details"): c["verify"] = "Date confirmate din fișa oficială a apelului."
        else: c["verify"] = "Date preluate din lista portalului."
        calls.append(c)
    # titluri identice cu termene diferite: NU unim fișele, le semnalăm (sursele rămân separate)
    groups = {}
    for c in calls: groups.setdefault(norm_title(c["title"]), []).append(c)
    for g in groups.values():
        if len(g) > 1 and len({x.get("deadline", "") for x in g}) > 1:
            for c in g: c["conflict"] = sorted({x.get("deadline") or "fără termen" for x in g if x is not c})
    # protecție la scăderi neobișnuite de volum: păstrăm ultimul set valid
    try:
        prev = json.load(open(os.path.join(ROOT, "fonduri-europene", "fonduri.json"), encoding="utf-8")).get("count", 0)
    except (OSError, ValueError):
        prev = 0
    if prev and len(calls) < 0.5 * prev and not getattr(a, "force", False):
        log(f"ALERTĂ: volum neobișnuit ({len(calls)} față de {prev} publicate anterior) – păstrez ultimul set valid."); return 0
    if len(calls) < CFG["min_items"]:
        log(f"Prea puține apeluri valide ({len(calls)}) – păstrez pagina existentă."); return 0

    luni = ["", "ianuarie","februarie","martie","aprilie","mai","iunie","iulie","august","septembrie","octombrie","noiembrie","decembrie"]
    d = datetime.datetime.now(TZ)
    if fetched_at:
        try: d = datetime.datetime.fromisoformat(fetched_at.replace("Z", "+00:00")).astimezone(TZ)
        except ValueError: pass
    updated = f"{d.day} {luni[d.month]} {d.year}, ora {d:%H:%M}"; iso_now = d.isoformat(timespec="seconds")
    S = CFG["site_url"]
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": S + "/fonduri-europene/#page", "url": S + "/fonduri-europene/", "name": "Fonduri europene active acum – apeluri de finanțare deschise",
         "inLanguage": "ro-RO", "dateModified": iso_now, "isPartOf": {"@id": S + "/#website"}, "publisher": {"@id": S + "/#org"},
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(calls),
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": cut(c["title"], 150), "url": c["url"]} for i, c in enumerate(calls[:100])]}},
        {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Acasă", "item": S + "/"},
            {"@type": "ListItem", "position": 2, "name": "Fonduri europene active", "item": S + "/fonduri-europene/"}]}]}
    nodl = sum(1 for c in calls if not c.get("deadline")); nconf = sum(1 for c in calls if c.get("conflict")); nup = sum(1 for c in calls if c.get("upcoming"))
    datanote = (f"Status preluat de la sursă (oportunitati-ue.gov.ro). {nodl} apeluri fără termen în sursă (de verificat)"
                + (f", {nconf} fișe cu titlu identic și termene diferite (semnalate)" if nconf else "") + (f", {nup} care urmează să se deschidă" if nup else "")
                + ". Bugetul afișat este bugetul total al apelului, nu finanțarea maximă per proiect.")
    tpl = open(os.path.join(ROOT, "robot", "template-fonduri.html"), encoding="utf-8").read()
    page = (tpl.replace("{{COUNT}}", str(len(calls))).replace("{{UPDATED}}", h(updated)).replace("{{UPDATED_ISO}}", iso_now).replace("{{DATANOTE}}", h(datanote))
               .replace("{{JSONLD}}", '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026") + "</script>")
               .replace("{{CARDS}}", "\n".join(card(c) for c in calls)))

    def score(c): return ((0 if c.get("upcoming") or c.get("conflict") or not c.get("deadline") else 1), (3 if c["domestic"] else 0) + (2 if set(c["cats"]) & {"imm","digital","energie","sanatate","educatie"} else 0) + (1 if c["budget"] else 0), c["opened_ts"] or 0)
    top = sorted(calls, key=score, reverse=True)[:CFG["teaser_count"]]
    # termenele din următoarele 10 zile: JS scade din total apelurile care expiră până la următoarea regenerare
    soon = ",".join(str(int(c["deadline_ts"])) for c in calls if c["deadline_ts"] and c["deadline_ts"] < time.time() + 10 * 86400)
    teaser = ('<div class="calls">' + "\n".join(card(c, True) for c in top) + "</div>"
              f'<p class="updated" style="margin-top:14px">Actualizat automat: {h(updated)} · <span class="js-call-total" data-total="{len(calls)}" data-soon="{soon}">{len(calls)}</span> apeluri active · sursa: oportunitati-ue.gov.ro</p>')
    if a.dry_run: print(teaser[:2000]); return 0

    write("fonduri-europene/index.html", page)
    norm = []
    for c in calls:
        det = c.get("details") or {}
        norm.append({"id": c["id"], "code": c.get("code") or None, "title": c["title"], "program": c.get("program", ""), "programDetail": det.get("programs") or None,
             "callType": det.get("callType") or None, "status": c.get("status", ""), "statusSource": "lista oportunitati-ue.gov.ro",
             "verification": c.get("verify"), "beneficiaries": det.get("beneficiaries", []), "beneficiaryTypes": c.get("ben", []),
             "domains": det.get("domains", []), "zones": det.get("zones", []), "regions": c.get("reg", []), "categories": c["cats"],
             "openingDateRaw": c.get("opened", ""), "openingDate": iso(c["opened_ts"]), "openingPrecision": c.get("op_prec"), "upcoming": c.get("upcoming", False),
             "deadlineRaw": c.get("deadline", ""), "deadline": iso(c["deadline_ts"]), "deadlinePrecision": c.get("dl_prec"),
             "deadlineSource": c.get("deadlineSource") or ("lista portalului" if c.get("deadline") else None),
             "timezone": "Europe/Bucharest (ora afișată de portal)", "conflictWith": c.get("conflict") or [],
             "budgetCallEU": det.get("budgetEU") or None, "budgetCallNational": c.get("budget") or None,
             "maxGrantPerProject": None, "officialUrl": c["url"], "source": "oportunitati-ue.gov.ro" if c["domestic"] else "ec.europa.eu (via oportunitati-ue.gov.ro)",
             "fetchedAt": iso_now, "verifiedAt": iso_now if det else None})
    write("fonduri-europene/fonduri.json", json.dumps({"schema": 3, "updated": iso_now, "fetchedAt": iso_now, "source": CFG["source_list"].format(1), "count": len(calls),
          "withoutDeadline": sum(1 for c in calls if not c.get("deadline")), "conflicts": sum(1 for c in calls if c.get("conflict")),
          "note": "Eligibilitatea nu este dedusă; condițiile oficiale sunt în ghidul fiecărui apel. Bugetul este bugetul total al apelului, nu finanțarea maximă per proiect.",
          "calls": norm}, ensure_ascii=False, indent=1))
    idx = os.path.join(ROOT, "index.html")
    s = open(idx, encoding="utf-8").read()
    s2, n = re.subn(r"<!--FONDURI-START-->.*?<!--FONDURI-END-->", lambda m: "<!--FONDURI-START-->\n" + teaser + "\n<!--FONDURI-END-->", s, count=1, flags=re.S)
    if n: write("index.html", s2)
    sm = os.path.join(ROOT, "sitemap.xml")
    if os.path.exists(sm):
        x = open(sm, encoding="utf-8").read(); today = d.date().isoformat()
        x = re.sub(r"(<loc>[^<]*/fonduri-europene/</loc><lastmod>)[^<]*", lambda m: m.group(1) + today, x)
        x = re.sub(r"(<loc>[^<]*\.com/</loc><lastmod>)[^<]*", lambda m: m.group(1) + today, x)
        write("sitemap.xml", x)
    log(f"OK – {len(calls)} apeluri publicate; actualizat {updated}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
