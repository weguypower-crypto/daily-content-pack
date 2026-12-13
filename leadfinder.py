#!/usr/bin/env python3
"""Kerala small-business lead finder - free sources only.

Discovery: OpenStreetMap via the public Overpass API (no key, no cost).
Signal:    each business's own published website is fetched and checked.
Output:    leads.csv (ranked, small) + summary.md
No API keys, no paid services, no messages sent to anyone.
"""
import json, csv, re, ssl, socket, sys, time, urllib.request, urllib.parse, urllib.error
import concurrent.futures as cf
from collections import Counter
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
AREAS = {
    "Kollam":       (8.82, 76.52, 8.95, 76.64),
    "Punalur":      (8.97, 76.88, 9.06, 76.98),
    "Trivandrum":   (8.44, 76.88, 8.57, 77.00),
    "Adoor":        (9.10, 76.66, 9.20, 76.80),
    "Pandalam":     (9.20, 76.66, 9.30, 76.80),
    "Kozhencherry": (9.30, 76.68, 9.40, 76.86),
    "Thiruvalla":   (9.34, 76.50, 9.44, 76.62),
}
MIRRORS = ["https://maps.mail.ru/osm/tools/overpass/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
UA = "KeralaLeadFinder/1.0 (free OSM lead research; contact: owner)"
MAX_LEADS = 40

CATMAP = {
 "dentist":"Dental clinic","clinic":"Clinic","doctors":"Clinic","healthcare":"Clinic","veterinary":"Vet clinic",
 "pharmacy":"Pharmacy","restaurant":"Restaurant","cafe":"Cafe","fast_food":"Restaurant",
 "fitness_centre":"Gym / fitness","sports_centre":"Gym / fitness","dance":"Dance school","swimming_pool":"Swimming school",
 "driving_school":"Driving school","language_school":"Tuition / institute","kindergarten":"School",
 "school":"School","college":"College","studio":"Studio","photo":"Photo studio","tailor":"Tailor / boutique",
 "car_rental":"Car rental","car_wash":"Car wash","bureau_de_change":"Money exchange","marketplace":"Market",
 "internet_cafe":"Internet cafe","hotel":"Hotel","guest_house":"Guest house","resort":"Resort",
 "car":"Car dealer","motorcycle":"Bike dealer","bakery":"Bakery","beauty":"Salon / spa","hairdresser":"Salon / spa",
 "clothes":"Clothing shop","furniture":"Furniture","electronics":"Electronics","mobile_phone":"Mobile shop",
 "hardware":"Hardware","jewelry":"Jewellery","gift":"Gift shop","florist":"Florist","butcher":"Butcher",
 "supermarket":"Supermarket","convenience":"Store","greengrocer":"Store","department_store":"Store",
 "travel_agency":"Travel agency","estate_agent":"Real estate","insurance":"Insurance","lawyer":"Law office",
 "accountant":"Accountant","architect":"Architect","company":"Company office","it":"IT office",
 "financial":"Finance office","educational_institution":"Institute","employment_agency":"Placement agency",
}
HIGH = {"Dental clinic":20,"Clinic":18,"Gym / fitness":20,"Salon / spa":20,"Restaurant":14,"Cafe":12,
        "School":18,"College":14,"Tuition / institute":18,"Dance school":18,"Driving school":16,
        "Vet clinic":16,"Hotel":14,"Resort":14,"Guest house":12,"Car dealer":16,"Bike dealer":16,
        "Real estate":16,"Travel agency":14,"Placement agency":14,"Law office":14,"Architect":14}
SOCIAL = ("facebook.com","instagram.com","wa.me","whatsapp.com","justdial","google.com/maps","goo.gl/maps",
          "linktr.ee","sites.google.com","business.site","blogspot","youtube.com","t.me")
PARKED = ("domain is for sale","buy this domain","this domain may be for sale","domain for sale","parked free",
          "sedoparking","hugedomains","afternic","dan.com","this domain is parked","default web site page",
          "account suspended","website is currently unavailable","index of /")
BOOK = ("book now","book appointment","book online","appointment","reserve","reservation","whatsapp",
        "enquire","enquiry","contact us","get a quote")
CHAINWORDS = ("agarwal","dr agarwal","airtel","jio","vodafone","bsnl","federal bank","sbi","hdfc","icici","canara","kerala gramin",
              "axis bank","union bank","indian bank","south indian bank","csb bank","esaf","muthoot","manappuram",
              "reliance","dmart","big bazaar","lulu","domino","kfc","mcdonald","pizza hut","subway","bata",
              "croma","poorvika","sangeetha","apollo","medplus","petrol","fuel","indian oil","hp petrol",
              "bharat petroleum","post office","government","govt","panchayat","municipal","police","court",
              "kseb","ksrtc","railway","temple","church","mosque","masjid")
SCORE_WEB = {"NO_WEBSITE":40,"DEAD":38,"TIMEOUT":36,"HTTP_404":36,"HTTP_403":30,"HTTP_503":34,"HTTP_308":26,
             "PARKED":35,"SOCIAL_ONLY":34,"THIN":32,"LIVE_WEAK":26,"TLS_ERROR":30,"LIVE_OK":0}
WEB_LABEL = {"NO_WEBSITE":"No website recorded in OpenStreetMap - quick check before calling",
             "SOCIAL_ONLY":"Only a Facebook/Instagram/directory page, no own site",
             "PARKED":"Domain exists but the page is parked or 'coming soon'",
             "THIN":"Site loads but has almost no content",
             "LIVE_WEAK":"Site loads but is weak (see notes)",
             "LIVE_OK":"Site looks fine - low priority",
             "DEAD":"Website address published but it did not load for us - open it yourself before calling",
             "TIMEOUT":"Website did not respond to our check - open it yourself before calling",
             "TLS_ERROR":"Website has a broken https certificate"}

def overpass_query(bbox):
    s,w,n,e = bbox; b = f"{s},{w},{n},{e}"
    return f"""[out:json][timeout:120];
(
 nwr["shop"]["name"]({b});
 nwr["amenity"~"^(dentist|clinic|doctors|pharmacy|restaurant|cafe|fast_food|veterinary|driving_school|car_rental|school|college|kindergarten|language_school|marketplace|car_wash|studio|internet_cafe|photo|tailor|bureau_de_change)$"]["name"]({b});
 nwr["office"]["name"]({b});
 nwr["healthcare"]["name"]({b});
 nwr["craft"]["name"]({b});
 nwr["leisure"~"^(fitness_centre|sports_centre|dance|swimming_pool|bowling_alley)$"]["name"]({b});
 nwr["tourism"~"^(hotel|guest_house|resort)$"]["name"]({b});
);
out center tags;"""

OSM_CACHE = "osm_cache.json"
SITE_CACHE = "site_cache.json"

def load_cache(path):
    try: return json.load(open(path))
    except Exception: return {}

def save_cache(path, obj):
    json.dump(obj, open(path, "w"))

def _overpass(data_q, timeout=150):
    body = urllib.parse.urlencode({"data": data_q}).encode()
    last = None
    for m in MIRRORS:
        try:
            req = urllib.request.Request(m, data=body, headers={"User-Agent": UA})
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read())["elements"]
        except Exception as ex:
            last = ex
            print(f"    mirror {m.split('/')[2]} failed ({type(ex).__name__} {getattr(ex,'code','')})", flush=True)
            time.sleep(2)
    raise RuntimeError(f"all overpass mirrors failed: {last!r}")

def _map_api(bbox, depth=0):
    """Fallback: OpenStreetMap main API map call (no key). Splits the box if it is too big."""
    s,w,n,e = bbox
    url = f"https://api.openstreetmap.org/api/0.6/map?bbox={w},{s},{e},{n}"
    import xml.etree.ElementTree as ET
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=180).read()
    except urllib.error.HTTPError as ex:
        if ex.code == 400 and depth < 2:
            print(f"    area too big, splitting ({depth+1})", flush=True)
            ms, mw = (s+n)/2, (w+e)/2
            out = []
            for sub in [(s,w,ms,mw),(s,mw,ms,e),(ms,w,n,mw),(ms,mw,n,e)]:
                out += _map_api(sub, depth+1); time.sleep(1)
            return out
        raise
    root = ET.fromstring(raw)
    els = []
    for el in root:
        if el.tag not in ("node","way","relation"): continue
        tags = {tg.get("k"): tg.get("v") for tg in el.findall("tag")}
        if not tags.get("name"): continue
        item = {"type": el.tag, "id": int(el.get("id")), "tags": tags}
        if el.tag == "node":
            item["lat"] = float(el.get("lat")); item["lon"] = float(el.get("lon"))
        else:
            b = el.find("bounds")
            if b is not None:
                item["center"] = {"lat": (float(b.get("minlat"))+float(b.get("maxlat")))/2,
                                  "lon": (float(b.get("minlon"))+float(b.get("maxlon")))/2}
        els.append(item)
    return els

def fetch_area(area, bbox, osm_cache, max_age_h=20):
    hit = osm_cache.get(area)
    if hit and time.time() - hit["at"] < max_age_h*3600:
        print(f"  {area}: {len(hit['elements'])} entries (cached)", flush=True)
        return hit["elements"]
    els = None
    try:
        els = _overpass(overpass_query(bbox))
    except Exception as ex:
        print(f"  {area}: full query failed, trying split queries ({ex})", flush=True)
        try:
            merged = {}
            for sub in overpass_query_split(bbox):
                for e in _overpass(sub, timeout=120):
                    merged[(e["type"], e["id"])] = e
            els = list(merged.values())
        except Exception as ex2:
            print(f"  {area}: split queries failed too ({ex2}); using OSM map API", flush=True)
            try:
                els = _map_api(bbox)
            except Exception as ex3:
                print(f"  {area}: map API failed as well ({ex3})", flush=True)
    if els:
        osm_cache[area] = {"at": time.time(), "elements": els}
        save_cache(OSM_CACHE, osm_cache)
        print(f"  {area}: {len(els)} entries", flush=True)
        return els
    print(f"  {area}: no data this run - keeping previous data if any", flush=True)
    return hit["elements"] if hit else []

def overpass_query_split(bbox):
    s,w,n,e = bbox; b = f"{s},{w},{n},{e}"
    return [
      f'[out:json][timeout:90];nwr["shop"]["name"]({b});out center tags;',
      f'[out:json][timeout:90];nwr["amenity"]["name"]({b});nwr["healthcare"]["name"]({b});out center tags;',
      f'[out:json][timeout:90];nwr["office"]["name"]({b});nwr["craft"]["name"]({b});nwr["leisure"]["name"]({b});nwr["tourism"]["name"]({b});out center tags;',
    ]

def pick(t, *keys):
    for k in keys:
        v = t.get(k)
        if v: return str(v).strip()
    return ""

def extract(area, els):
    out = []
    for e in els:
        t = e.get("tags", {})
        name = pick(t, "name", "name:en")
        if not name: continue
        cat = "Other"
        for k in ("shop","amenity","office","healthcare","craft","leisure","tourism"):
            if t.get(k):
                v = t[k]
                cat = CATMAP.get(v, v.replace("_"," ").title() if v not in ("yes",) else "Other"); break
        raw_phone = pick(t,"phone","contact:phone","contact:mobile","mobile","phone:mobile")
        cands = [p for p in re.split(r"[;/,]|\s{2,}", raw_phone) if p]
        phone = ""
        for c in cands:
            d = re.sub(r"[^0-9]", "", c)
            if len(d) > 10 and d.startswith("91"): d = d[-10:]
            if len(d) == 11 and d.startswith("0"): d = d[1:]
            if len(d) == 10 and d[0] in "6789":
                phone = "+91" + d; break
        if not phone:
            d = re.sub(r"[^0-9]", "", raw_phone)
            if len(d) >= 10: phone = "+" + d
        addr = ", ".join(x for x in [pick(t,"addr:housenumber"),pick(t,"addr:street"),
                                     pick(t,"addr:suburb"),pick(t,"addr:city"),pick(t,"addr:postcode")] if x)
        out.append(dict(area=area, name=name, cat=cat, phone=phone,
                        email=pick(t,"email","contact:email"),
                        web=pick(t,"website","contact:website","url"),
                        addr=addr, hours=pick(t,"opening_hours"), brand=pick(t,"brand"),
                        osm=f"https://www.openstreetmap.org/{e['type']}/{e['id']}"))
    return out

CTX = ssl.create_default_context(); CTX.check_hostname=False; CTX.verify_mode=ssl.CERT_NONE

def check_site(r, site_cache, max_age_d=7):
    u = r.get("web","").strip()
    if not u: return "NO_WEBSITE", "", ""
    c = site_cache.get(u)
    if c and time.time() - c["at"] < max_age_d*86400:
        return c["status"], u, c["note"]
    if not u.startswith(("http://","https://")): u = "http://" + u
    if any(s in u.lower() for s in SOCIAL):
        return "SOCIAL_ONLY", u, "social/directory page only"
    try:
        req = urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"})
        resp = urllib.request.urlopen(req, timeout=10, context=CTX)
        body = resp.read(400000).decode("utf-8","ignore")
    except urllib.error.HTTPError as e:
        res = (f"HTTP_{e.code}", f"server returned {e.code}")
    except ssl.SSLError:
        res = ("TLS_ERROR", "certificate error")
    except (socket.timeout, TimeoutError):
        res = ("TIMEOUT", "no response in 10s")
    except Exception as e:
        res = ("DEAD", f"does not load ({type(e).__name__})")
    else:
        res = None
    if res:
        site_cache[u] = {"at": time.time(), "status": res[0], "note": res[1]}
        return res[0], u, res[1]
    low = body.lower(); text = re.sub(r"<[^>]+>"," ", low)
    res = _classify(low, text)
    site_cache[u] = {"at": time.time(), "status": res[0], "note": res[1]}
    return res[0], u, res[1]

def _classify(low, text):
    if any(p in low for p in PARKED): return "PARKED", "parked / for sale page"
    if len(text.strip()) < 900 and ("coming soon" in low or "under construction" in low):
        return "PARKED", "coming soon / under construction"
    if len(text.strip()) < 400: return "THIN", "almost no content"
    flags = []
    if "<form" not in low: flags.append("no contact form")
    if not any(b in text for b in BOOK): flags.append("no booking or contact wording")
    if 'name="viewport"' not in low and "name='viewport'" not in low: flags.append("not mobile-friendly")
    if "wix.com" in low or "squarespace" in low: flags.append("template builder")
    return ("LIVE_WEAK", "; ".join(flags)) if flags else ("LIVE_OK", "")

ROADNOISE = (" road"," street"," junction"," bridge"," avenue"," highway"," lane"," bypass"," beach"," corner"," cross"," path"," canal"," river"," nagar road")
PUBLIC = ("govt","government","panchayat","municipal","corporation","kseb","ksrtc","police","court","post office",
          "collectorate","taluk","village office","bdo office","ghs","ghss","gups","glps","gmlps","gghss",
          "higher secondary school, kollam","public library","project office","it @ school","district office","sub district","fire station","primary health centre","phc ",
          "community health centre","anganwadi","sub registrar","sub treasury","treasury office","railway station")

def is_noise(r):
    n = r["name"].lower().strip()
    if any(n.endswith(x) or (x in n and len(n) < 32) for x in ROADNOISE) and not r["web"]:
        return True
    if any(p in n for p in PUBLIC):
        return True
    return False

def score(r):
    s = SCORE_WEB.get(r["web_status"], 20)
    s += HIGH.get(r["cat"], 4)
    if r["phone"]: s += 15
    if r["email"]: s += 5
    if r["addr"]: s += 4
    if r["hours"]: s += 3
    low = r["name"].lower() + " " + r["brand"].lower()
    if any(c in low for c in CHAINWORDS): s -= 25
    if r["web_status"] == "LIVE_OK": s -= 20
    return s

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["fetch","check","all"])
    ap.add_argument("--area", default="", help="only this area, for a slow connection")
    ap.add_argument("--max-leads", type=int, default=MAX_LEADS)
    a = ap.parse_args()
    started = datetime.now(IST)
    osm_cache = load_cache(OSM_CACHE)
    site_cache = load_cache(SITE_CACHE)
    if a.stage == "fetch":
        for area, bbox in AREAS.items():
            if a.area and area != a.area: continue
            print(f"fetching {area} ...", flush=True)
            fetch_area(area, bbox, osm_cache)
        return
    all_rows = []
    for area, bbox in AREAS.items():
        els = fetch_area(area, bbox, osm_cache)
        all_rows += extract(area, els)
    print(f"named businesses: {len(all_rows)}")
    # keep businesses that publish a phone (so the list is actionable) or an email
    rows, seen = [], {}
    for r in all_rows:
        if not (r["phone"] or r["email"]): continue
        k = (re.sub(r"[^a-z0-9]","",r["name"].lower()), r["area"])
        if k in seen:
            if not seen[k]["phone"] and r["phone"]: seen[k].update(r)
            continue
        seen[k] = r; rows.append(r)
    print(f"with published phone/email: {len(rows)}")
    web = [r for r in rows if r["web"]]
    print(f"checking {len(web)} websites ...", flush=True)
    with cf.ThreadPoolExecutor(max_workers=40) as ex:
        res = list(ex.map(lambda r: check_site(r, site_cache), web))
    save_cache(SITE_CACHE, site_cache)
    for r,(st,url,note) in zip(web,res):
        r["web_status"], r["web_url"], r["web_note"] = st, url, note
    for r in rows:
        if not r["web"]: r["web_status"], r["web_url"], r["web_note"] = "NO_WEBSITE","","no website published in OpenStreetMap"
    try: bchecks = json.load(open("browser_checks.json"))
    except Exception: bchecks = {}
    for r in rows:
        r["score"] = score(r)
        bc = bchecks.get(r["name"])
        if bc:
            r["browser_check"] = bc.get("note","")
            r["drop"] = bc.get("verdict") == "drop"
        r["why"] = WEB_LABEL.get(r["web_status"], f"website problem: {r['web_note']}")
        if r["web_note"] and r["web_status"] in ("LIVE_WEAK","LIVE_OK"): r["why"] += f" ({r['web_note']})"
        if r.get("browser_check"): r["why"] += " | " + r["browser_check"]
    leads = [r for r in rows if r["phone"] and r["score"] > 0 and r["web_status"] != "LIVE_OK" and not is_noise(r) and not r.get("drop")]
    leads.sort(key=lambda r: -r["score"])
    leads = leads[:a.max_leads]
    stamp = started.strftime("%Y-%m-%d")
    with open("leads.csv","w",newline="",encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Rank","Business","Category","Area","Phone","Email","Address","Website published","Website check","Why it is a prospect","Google Maps","OSM source"])
        for i,r in enumerate(leads,1):
            maps = "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(f"{r['name']} {r['area']} Kerala")
            w.writerow([i, r["name"], r["cat"], r["area"], r["phone"], r["email"], r["addr"],
                        r["web"], r["web_status"], r["why"], maps, r["osm"]])
    counts = Counter(r["web_status"] for r in rows)
    no_site = counts["NO_WEBSITE"]
    weak = sum(v for k,v in counts.items() if k not in ("NO_WEBSITE","LIVE_OK"))
    lines = [f"# Kerala lead finder - {stamp}", "",
             f"Run at {started.strftime('%H:%M IST')} from OpenStreetMap (free, no API key).", "",
             f"- Businesses with a published phone/email found: **{len(rows)}**",
             f"- No website recorded at all: **{no_site}**",
             f"- Website published but dead / parked / weak / social-only: **{weak}**",
             f"- Ranked leads in leads.csv: **{len(leads)}**", "",
             "Nothing was sent to any business. Phone numbers and emails are only what the business publishes in OpenStreetMap.",
             "", "## Today's top 10", ""]
    for i,r in enumerate(leads[:10],1):
        lines.append(f"{i}. **{r['name']}** ({r['cat']}, {r['area']}) - {r['phone']} - {r['why']}")
    open("summary.md","w",encoding="utf-8").write("\n".join(lines)+"\n")
    json.dump({"run_at": started.isoformat(), "businesses": len(rows), "no_website": no_site,
               "weak_or_broken": weak, "leads": len(leads), "statuses": dict(counts)},
              open("last_run.json","w"), indent=2)
    print("\n".join(lines[:12]))
    print("statuses:", dict(counts))

if __name__ == "__main__":
    main()
