#!/usr/bin/env python3
"""AppDisco artifact verisi: feed.json -> art/data.json + art/ic/<YYYYMMDD>-<n>.webp + art/manifest.json

GitHub Actions'ta (appdisco7/appdisco7.github.io, assets.yml) calisir. Pillow gerekir.
Ikonlar gun gun paketlenir; bir gunun oyun listesi degismediyse o gunun paketleri
yeniden uretilmez (onceki art/data.json'dan eslesme alinir). manifest.json her dosyanin
sha256'sini tutar; Claude'un gunluk gorevi yalnizca degisen dosyalari artifact'a yukler.
"""
import hashlib, io, json, os, re, sys, time, glob
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.parse import unquote
from PIL import Image
try:
    import pycountry
except Exception:
    pycountry = None
try:
    from google_play_scraper import app as gp_app
except Exception:  # yerel test
    gp_app = None

SRC = sys.argv[1] if len(sys.argv) > 1 else "feed.json"
OUT = sys.argv[2] if len(sys.argv) > 2 else "art"
RANKS = sys.argv[3] if len(sys.argv) > 3 else "ranks.json"
WATCH = sys.argv[4] if len(sys.argv) > 4 else "watch.json"
CREATIVES = sys.argv[5] if len(sys.argv) > 5 else "creatives.json"
CW, CH, CPER, CCOLS = 108, 192, 128, 16   # creative kucuk resimleri (9:16 kutu)
RANK_WINDOW = 90   # artifact'a giden son gun sayisi (arsivin tamami ranks.json'da kalir)
PX = 96
PER = 256
COLS = 16
QUAL = int(os.environ.get("ICON_QUALITY", "60"))
OFFLINE = os.environ.get("ICON_OFFLINE")


def small_url(u):
    u = re.sub(r"/\d+x\d+bb\.(jpg|png|webp)$", "/%dx%dbb.jpg" % (PX, PX), u)
    u = re.sub(r"=s\d+$", "=s%d" % PX, u)
    if "googleusercontent.com" in u and not re.search(r"=[sw]\d+", u):
        u += "=s%d" % PX
    return u


def fetch(u):
    if not u:
        return None
    if OFFLINE:
        h = abs(hash(u))
        return Image.new("RGB", (PX, PX), (h % 256, (h >> 8) % 256, (h >> 16) % 256))
    for attempt in range(3):
        try:
            with urlopen(Request(small_url(u), headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
                im = Image.open(io.BytesIO(r.read())).convert("RGB")
                return im.resize((PX, PX), Image.LANCZOS) if im.size != (PX, PX) else im
        except Exception:
            time.sleep(1 + attempt)
    return None


ALIAS = {"usa": "US", "u.s.a": "US", "u.s.": "US", "us": "US", "united states of america": "US", "america": "US",
         "uk": "GB", "u.k.": "GB", "england": "GB", "scotland": "GB", "great britain": "GB",
         "turkey": "TR", "türkiye": "TR", "turkiye": "TR", "korea": "KR", "south korea": "KR",
         "republic of korea": "KR", "vietnam": "VN", "viet nam": "VN", "russia": "RU", "hong kong": "HK",
         "hong kong sar": "HK", "taiwan": "TW", "uae": "AE", "dubai": "AE", "czech republic": "CZ",
         "china": "CN", "p.r. china": "CN", "prc": "CN", "macau": "MO", "iran": "IR", "palestine": "PS"}
PUB_LIMIT = int(os.environ.get("PUB_LIMIT", "1500"))   # calisma basina en cok yeni yayinci sorgusu


def country_of(addr):
    """Gelistirici adresinin son satirlarindan ulke kodu."""
    if not addr:
        return ""
    parts = [x.strip(" .") for x in re.split(r"[\n,]", addr) if x.strip(" .")]
    for x in reversed(parts[-3:]):
        base = re.sub(r"[\d-]+", " ", x).split()
        for cand in [x, " ".join(base)] + [" ".join(base[-n:]) for n in (3, 2, 1) if len(base) > n]:
            k = cand.lower()
            if not k:
                continue
            if k in ALIAS:
                return ALIAS[k]
            if len(k) <= 2:      # CA, GA, IN gibi eyalet kisaltmalari ulke sanilmasin
                continue
            if pycountry:
                try:
                    return pycountry.countries.lookup(cand).alpha_2
                except LookupError:
                    pass
                try:
                    return pycountry.countries.search_fuzzy(cand)[0].alpha_2 if len(cand) > 3 else ""
                except LookupError:
                    pass
    return ""


def norm_pub(n):
    n = re.sub(r"[^a-z0-9]+", " ", (n or "").lower())
    n = re.sub(r"\b(ltd|llc|inc|limited|co|corp|corporation|gmbh|sa|as|a s|anonim sirketi|ltd sti|pte|oy|ab|games?|studios?)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def publisher_countries(recs, path):
    """Yayinci -> ulke (Google Play gelistirici adresinden). Onbellek art/pubcountry.json."""
    try:
        cache = json.load(open(path, encoding="utf-8"))
    except Exception:
        cache = {}
    todo = {}
    for r in recs:
        if r["platform"] == "Android" and r.get("artist"):
            k = "a|" + r["artist"]
            if k not in cache and k not in todo:
                todo[k] = str(r["id"])
    todo = list(todo.items())[:PUB_LIMIT]

    def look(item):
        k, pkg = item
        if not gp_app:
            return k, None
        for attempt in range(2):
            try:
                d = gp_app(pkg, lang="en", country="us")
                return k, country_of(d.get("developerAddress") or "") or "?"
            except Exception as e:
                if "not found" in str(e).lower():
                    return k, "?"
                time.sleep(2 + attempt * 3)
        return k, None
    t0, got = time.time(), 0
    with ThreadPoolExecutor(8) as ex:
        for k, c in ex.map(look, todo):
            if c is not None:
                cache[k] = c
                got += 1
    json.dump(cache, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    by_name = {}
    for k, c in cache.items():
        if c and c != "?":
            by_name.setdefault(norm_pub(k[2:]), c)
    print(f"yayinci ulkesi: {got}/{len(todo)} yeni sorgu, onbellek {len(cache)}, {time.time()-t0:.0f} sn")

    def of(r):
        if r["platform"] == "Android":
            c = cache.get("a|" + (r.get("artist") or ""), "")
            if c and c != "?":
                return c
        return by_name.get(norm_pub(r.get("artist")), "")
    return of


def build_ranks():
    """ranks.json (ST ABD iOS Games chart arsivi) -> art/ranks.json + art/ic/r-<n>.webp.
    Ikon sirasi art/rank_icons.json'da sabit tutulur (yalnizca sona eklenir); boylece yalnizca
    yeni ikon eklenen son paket degisir."""
    try:
        arc = json.load(open(RANKS, encoding="utf-8"))
    except Exception as e:
        print("ranks.json yok/okunamadi:", e)
        arc = {}
    try:
        warc = json.load(open(WATCH, encoding="utf-8"))
    except Exception:
        warc = {}
    charts, apps = arc.get("charts") or {}, dict(arc.get("apps") or {})
    dates = sorted({d for c in charts.values() for d in c})[-RANK_WINDOW:]
    used = []
    for d in dates:
        for c in charts.values():
            for x in c.get(d, []):
                used.append(str(x))
    rising = arc.get("rising") or {}
    rweeks = {}
    for key, weeks in rising.items():
        for wk in sorted(weeks)[-4:]:
            rweeks.setdefault(key, []).append(wk)
            for r in weeks[wk]:
                used.append(str(r["id"]))
    used = list(dict.fromkeys(used))
    # Marketing > Advertisers: reklam veren oyunlarin ikonlari da r-* paketlerine girer
    try:
        carc = json.load(open(CREATIVES, encoding="utf-8"))
    except Exception:
        carc = {}
    adkeys = []
    for k, v in (carc.get("ad_apps") or {}).items():
        adkeys.append(k)
        if v.get("icon") and not apps.get(k, {}).get("icon"):
            apps[k] = dict(apps.get(k, {}), icon=v["icon"])
    wgames = {k: g for k, g in (warc.get("games") or {}).items() if g.get("on")}
    wkeys = []
    for k, g in wgames.items():
        ik = g["id"]
        wkeys.append(ik)
        if ik not in apps and (g.get("meta") or {}).get("icon"):
            apps[ik] = {"icon": g["meta"]["icon"]}
    if not used and not wkeys:
        return {}, None
    pool = list(dict.fromkeys(used + wkeys + adkeys))
    order_path = os.path.join(OUT, "rank_icons.json")
    try:
        order = json.load(open(order_path, encoding="utf-8"))
    except Exception:
        order = {"ids": [], "miss": []}
    pos = {k: i for i, k in enumerate(order["ids"])}
    miss = set(order.get("miss", []))
    new = [k for k in pool if k not in pos and k not in miss and apps.get(k, {}).get("icon")]
    with ThreadPoolExecutor(32) as ex:
        ims = list(ex.map(lambda k: fetch(apps[k]["icon"]), new))
    add = []
    for k, im in zip(new, ims):
        if im is None:
            miss.add(k)
        else:
            pos[k] = len(order["ids"]); order["ids"].append(k); add.append((pos[k], im))
    # yalnizca yeni ikon dusen paketleri guncelle (yoksa bastan uret)
    touched = sorted({i // PER for i, _ in add})
    for si in sorted(set(touched) | {i // PER for i in range(len(order["ids"])) if not os.path.exists(os.path.join(OUT, "ic", "r-%d.webp" % (i // PER)))}):
        ids = order["ids"][si * PER:(si + 1) * PER]
        rows = (len(ids) + COLS - 1) // COLS
        path = os.path.join(OUT, "ic", "r-%d.webp" % si)
        sheet = Image.new("RGB", (COLS * PX, rows * PX), (238, 238, 238))
        have = {}
        try:
            old = Image.open(path).convert("RGB")
            sheet.paste(old, (0, 0))
            have = {j for j in range(min(len(ids), (old.size[1] // PX) * COLS))}
        except Exception:
            pass
        fresh = {i: im for i, im in add}
        need = [(j, ids[j]) for j in range(len(ids)) if j not in have and si * PER + j not in fresh]
        with ThreadPoolExecutor(32) as ex:
            got = list(ex.map(lambda t: fetch(apps.get(t[1], {}).get("icon")), need))
        for (j, _), im in zip(need, got):
            if im is not None:
                sheet.paste(im, ((j % COLS) * PX, (j // COLS) * PX))
        for i, im in add:
            if i // PER == si:
                j = i % PER
                sheet.paste(im, ((j % COLS) * PX, (j // COLS) * PX))
        sheet.save(path, "WEBP", quality=QUAL, method=4)
    order["miss"] = sorted(miss)
    json.dump(order, open(order_path, "w", encoding="utf-8"), separators=(",", ":"))
    sheets = {}
    for i in range(len(order["ids"])):
        n = "r-%d" % (i // PER)
        sheets[n] = sheets.get(n, 0) + 1
    idx, alist = {}, []
    for k in used:
        a = apps.get(k, {})
        p = pos.get(k)
        idx[k] = len(alist)
        alist.append({"id": k, "n": a.get("n", ""), "a": a.get("a", ""), "au": a.get("au", ""), "u": a.get("u", ""),
                      "g": a.get("g", []), "r": a.get("r", ""),
                      "sh": "r-%d" % (p // PER) if p is not None else "", "ix": p % PER if p is not None else -1})
    out = {"generated": arc.get("generated", ""), "country": arc.get("country", "US"), "dates": dates,
           "charts": {c: [[idx[str(x)] for x in v.get(d, [])] for d in dates] for c, v in charts.items()},
           "apps": alist, "sheets": sheets,
           "rising": {key: [{"week": wk, "rows": [dict(r, i=idx[str(r["id"])]) for r in rising[key][wk] if str(r["id"]) in idx]}
                            for wk in wks] for key, wks in rweeks.items()},
           "wranks": arc.get("watch_ranks") or {}}
    if dates:
        with open(os.path.join(OUT, "ranks.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    wout = {"generated": warc.get("generated", ""), "countries": warc.get("countries", []), "sheets": sheets, "games": []}
    for k, g in wgames.items():
        p = pos.get(g["id"])
        wout["games"].append({"k": k, "p": g["p"], "id": g["id"], "added": g.get("added", ""), "meta": g.get("meta") or {},
                              "hist": (g.get("hist") or [])[-120:], "upd": g.get("upd") or [], "st": g.get("status") or "", "xp": g.get("xp"), "xp_at": g.get("xp_at", ""), "xp_new": bool(g.get("xp_new")),
                              "sh": "r-%d" % (p // PER) if p is not None else "", "ix": p % PER if p is not None else -1})
    with open(os.path.join(OUT, "watch.json"), "w", encoding="utf-8") as f:
        json.dump(wout, f, ensure_ascii=False, separators=(",", ":"))
    out["has_ranks"] = bool(dates)
    ADS_POS.update(pos)
    print(f"ranks: {len(dates)} gun, {len(alist)} oyun, {len(add)} yeni ikon, paket {sorted(sheets)}")
    return sheets, out


ADS_POS = {}


def build_ads(arc):
    """creatives.json["ads"] -> {apps:[...], cats:{puzzle:{week, prev_week, nets:{net:[[i, rank, sov, prev_rank]]}, hist:{net:{i:[rank..]}}, weeks:[...]}}}"""
    ads, info = arc.get("ads") or {}, arc.get("ad_apps") or {}
    idx, alist = {}, []

    def ai(k):
        if k not in idx:
            a = info.get(k, {})
            p = ADS_POS.get(k)
            idx[k] = len(alist)
            alist.append({"id": k, "n": a.get("n", ""), "a": a.get("a", ""), "u": a.get("u", ""), "g": a.get("g", ""),
                          "rel": a.get("rel", ""), "t": a.get("t", 0), "s": (arc.get("ad_sales") or {}).get(k),
                          "sh": "r-%d" % (p // PER) if p is not None else "", "ix": p % PER if p is not None else -1})
        return idx[k]
    cats = {}
    for cat, weeks in ads.items():
        wks = sorted(weeks)
        if not wks:
            continue
        cur, prev = weeks[wks[-1]], (weeks[wks[-2]] if len(wks) > 1 else None)
        nets = {}
        for net, rows in cur.items():
            pr = {r["id"]: n + 1 for n, r in enumerate(prev[net])} if prev is not None and net in prev else None
            nets[net] = [[ai(r["id"]), n + 1, r.get("sov"), (pr.get(r["id"]) if pr is not None else -1)] for n, r in enumerate(rows)]
        hist = {}
        for net in nets:
            h = {}
            for wk in wks:
                for n, r in enumerate(weeks[wk].get(net) or []):
                    if r["id"] in idx:
                        h.setdefault(str(idx[r["id"]]), {})[wk] = n + 1
            hist[net] = {k: [v.get(w) for w in wks] for k, v in h.items()}
        cats[cat] = {"week": wks[-1], "prev_week": wks[-2] if len(wks) > 1 else "", "weeks": wks, "nets": nets, "hist": hist}
    return {"apps": alist, "cats": cats} if cats else None


def fetch_thumb(u):
    """Creative kucuk resmi -> CW x CH kutuya ortalanmis (kenar bosluklari koyu)."""
    if not u:
        return None
    if OFFLINE:
        h = abs(hash(u))
        return Image.new("RGB", (CW, CH), (h % 256, (h >> 8) % 256, (h >> 16) % 256))
    for attempt in range(3):
        try:
            with urlopen(Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                im = Image.open(io.BytesIO(r.read())).convert("RGB")
            im.thumbnail((CW, CH), Image.LANCZOS)
            box = Image.new("RGB", (CW, CH), (24, 24, 28))
            box.paste(im, ((CW - im.width) // 2, (CH - im.height) // 2))
            return box
        except Exception:
            time.sleep(1 + attempt)
    return None


def build_creatives():
    """creatives.json (ST Ad Intelligence) -> art/creatives.json + art/ic/c-<n>.webp.
    Kucuk resim sirasi art/creative_thumbs.json'da sabit (yalnizca sona eklenir)."""
    try:
        arc = json.load(open(CREATIVES, encoding="utf-8"))
    except Exception as e:
        print("creatives.json yok/okunamadi:", e)
        return {}, None
    rising, watched, apps = arc.get("rising") or {}, arc.get("tracked") or {}, arc.get("apps") or {}
    # her kategori icin son hafta: ag basina ilk 30 (Top) + onceki haftaya gore payi en cok artan 80 (Fastest growing)
    sel = {}
    for k, weeks in rising.items():
        wks = sorted(weeks)
        if not wks:
            continue
        cur = [u for u in weeks[wks[-1]] if u.get("type") != "banner"]  # banner'lar Top/Fastest growing'de gosterilmez
        prev = {u["id"]: u.get("share") or 0 for u in weeks[wks[-2]]} if len(wks) > 1 else None
        rows = []
        for u in cur:
            r = dict(u)
            if prev is not None:
                r["prev"] = prev.get(u["id"], 0)
                r["was"] = 1 if u["id"] in prev else 0
            rows.append(r)
        bynet = {}
        for r in rows:
            bynet.setdefault(r.get("net"), []).append(r)
        top = [r for v in bynet.values() for r in sorted(v, key=lambda r: -(r.get("share") or 0))[:30]]
        for r in top:
            r["t"] = 1
        grow = sorted((r for r in rows if prev is not None), key=lambda r: (r.get("share") or 0) - r["prev"], reverse=True)[:80]
        for r in grow:
            r["g"] = 1
        ids, out_rows = set(), []
        for r in top + grow:
            if r["id"] in ids:
                for x in out_rows:
                    if x["id"] == r["id"] and r.get("g"):
                        x["g"] = 1
                continue
            ids.add(r["id"]); out_rows.append(r)
        sel[k] = {"week": wks[-1], "prev_week": wks[-2] if len(wks) > 1 else "", "rows": out_rows}
    units = [u for v in sel.values() for u in v["rows"]]
    units += list(watched.values())
    order_path = os.path.join(OUT, "creative_thumbs.json")
    try:
        order = json.load(open(order_path, encoding="utf-8"))
    except Exception:
        order = {"ids": [], "miss": []}
    pos = {u: i for i, u in enumerate(order["ids"])}
    miss = set(order.get("miss", []))
    todo, seen = [], set()
    for u in units:
        if u["id"] not in pos and u["id"] not in miss and u["id"] not in seen and u.get("thumb"):
            todo.append(u); seen.add(u["id"])
    with ThreadPoolExecutor(16) as ex:
        ims = list(ex.map(lambda u: fetch_thumb(u.get("thumb")), todo))
    add = []
    for u, im in zip(todo, ims):
        if im is None:
            miss.add(u["id"]); continue
        pos[u["id"]] = len(order["ids"]); order["ids"].append(u["id"]); add.append((pos[u["id"]], im))
    for si in sorted({i // CPER for i, _ in add}):
        path = os.path.join(OUT, "ic", "c-%d.webp" % si)
        n = min(CPER, len(order["ids"]) - si * CPER)
        rows = (n + CCOLS - 1) // CCOLS
        sheet = Image.new("RGB", (CCOLS * CW, rows * CH), (24, 24, 28))
        if os.path.exists(path):
            old = Image.open(path).convert("RGB")
            sheet.paste(old, (0, 0))
        for i, im in add:
            if i // CPER == si:
                j = i % CPER
                sheet.paste(im, ((j % CCOLS) * CW, (j // CCOLS) * CH))
        sheet.save(path, "WEBP", quality=70, method=4)
    order["miss"] = sorted(miss)
    json.dump(order, open(order_path, "w", encoding="utf-8"), separators=(",", ":"))
    sheets = {}
    for i in range(len(order["ids"])):
        n = "c-%d" % (i // CPER)
        sheets[n] = sheets.get(n, 0) + 1

    def row(u):
        p = pos.get(u["id"])
        r = {k: u.get(k) for k in ("id", "cid", "app", "p", "net", "type", "fs", "ls", "share", "prev", "was", "g", "t", "dur", "w", "h", "url", "html", "msg", "rank", "seen") if u.get(k) not in (None, "")}
        r["sh"], r["ix"] = ("c-%d" % (p // CPER), p % CPER) if p is not None else ("", -1)
        return r
    out = {"generated": arc.get("generated", ""), "tw": CW, "th": CH, "cols": CCOLS, "sheets": sheets,
           "rising": {k: [{"week": v["week"], "prev_week": v["prev_week"], "rows": [row(u) for u in v["rows"]]}] for k, v in sel.items()},
           "tracked": sorted((row(u) for u in watched.values()), key=lambda r: (r.get("fs") or "", r.get("share") or 0), reverse=True),
           "apps": apps}
    try:
        ads = build_ads(arc)
    except Exception as e:
        print("ads atlandi:", e)
        ads = None
    if ads:
        out["ads"] = ads
    with open(os.path.join(OUT, "creatives.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"creatives: {sum(len(w['rows']) for v in out['rising'].values() for w in v)} rising, {len(out['tracked'])} tracked, {len(add)} yeni resim, paket {sorted(sheets)}")
    return sheets, out


# ---- Store onizlemesi: magaza bilgisi + ekran goruntusu paketleri (art/store.json + art/ic/s-<n>.webp) ----
SW, SH, SPER, SCOLS, SHOTS = 96, 208, 128, 16, 3
STORE_DAYS = 7   # bilgi bu kadar gunde bir yenilenir; ekran goruntuleri bir kez paketlenir


def shot_url(u):
    if "mzstatic.com" in u:
        return re.sub(r"/[^/]+\.(jpg|jpeg|png|webp)$", "/%dx0w.jpg" % (SW * 2 + 8), u)
    if "googleusercontent.com" in u or "ggpht.com" in u:
        return re.sub(r"=[^/]*$", "", u) + "=w%d-h%d" % (SW * 2, SH * 2)
    return u


def fetch_shot(u):
    if not u:
        return None
    if OFFLINE:
        h = abs(hash(u))
        return Image.new("RGB", (SW, SH), (h % 256, (h >> 8) % 256, (h >> 16) % 256))
    for attempt in range(2):
        try:
            with urlopen(Request(shot_url(u), headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
                im = Image.open(io.BytesIO(r.read())).convert("RGB")
            im.thumbnail((SW, SH), Image.LANCZOS)
            box = Image.new("RGB", (SW, SH), (24, 24, 28))
            box.paste(im, ((SW - im.size[0]) // 2, (SH - im.size[1]) // 2))
            return box
        except Exception:
            time.sleep(1 + attempt)
    return None


def ios_details(ids):
    out = {}
    for i in range(0, len(ids), 100):
        try:
            with urlopen(Request("https://itunes.apple.com/lookup?country=us&entity=software&id=" + ",".join(ids[i:i + 100]),
                                 headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
                res = json.loads(r.read()).get("results") or []
        except Exception as e:
            print("itunes lookup hata:", e)
            continue
        for x in res:
            if not x.get("trackId"):
                continue
            out[str(x["trackId"])] = {
                "n": x.get("trackName", ""), "a": x.get("sellerName") or x.get("artistName", ""),
                "d": (x.get("description") or "")[:420], "ra": round(x.get("averageUserRating") or 0, 1),
                "rc": x.get("userRatingCount") or 0, "g": ", ".join((x.get("genres") or [])[:3]),
                "v": x.get("version", ""), "upd": (x.get("currentVersionReleaseDate") or "")[:10],
                "rel": (x.get("releaseDate") or "")[:10], "sz": int(x.get("fileSizeBytes") or 0) // 1048576,
                "ca": x.get("contentAdvisoryRating", ""), "pr": x.get("formattedPrice", ""),
                "icon": x.get("artworkUrl100", ""),
                "ss": (x.get("screenshotUrls") or x.get("ipadScreenshotUrls") or [])[:SHOTS]}
        time.sleep(0.5)
    return out


def gp_details(pkg):
    if gp_app is None:
        return None
    for attempt in range(2):
        try:
            x = gp_app(pkg, lang="en", country="us")
            return {"n": x.get("title", ""), "a": x.get("developer", ""), "d": (x.get("description") or "")[:420],
                    "ra": round(x.get("score") or 0, 1), "rc": x.get("ratings") or 0, "ins": x.get("installs") or "",
                    "g": x.get("genre", ""), "v": x.get("version") or "", "upd": time.strftime("%Y-%m-%d", time.gmtime(x["updated"])) if x.get("updated") else "",
                    "rel": x.get("released") or "", "ca": x.get("contentRating", ""), "icon": x.get("icon", ""),
                    "ss": (x.get("screenshots") or [])[:SHOTS]}
        except Exception as e:
            if "not found" in str(e).lower() or "404" in str(e):
                return {}
            time.sleep(2)
    return None


def build_store(keys):
    """keys: ["i:<id>" | "a:<pkg>"] -> art/store.json + art/ic/s-<n>.webp"""
    path = os.path.join(OUT, "store.json")
    try:
        old = json.load(open(path, encoding="utf-8")).get("apps") or {}
    except Exception:
        old = {}
    today = time.strftime("%Y-%m-%d", time.gmtime())
    cutoff = time.strftime("%Y-%m-%d", time.gmtime(time.time() - STORE_DAYS * 86400))
    keys = list(dict.fromkeys(keys))
    stale = [k for k in keys if (old.get(k) or {}).get("at", "") < cutoff]
    info = {}
    ios = [k[2:] for k in stale if k.startswith("i:")]
    for k, v in ios_details(ios).items():
        info["i:" + k] = v
    andr = [k[2:] for k in stale if k.startswith("a:")]
    with ThreadPoolExecutor(8) as ex:
        for pkg, v in zip(andr, ex.map(gp_details, andr)):
            if v is not None:
                info["a:" + pkg] = v
    apps = {}
    for k in keys:
        if k in info:
            apps[k] = dict(info[k], at=today)
            if k in old and old[k].get("sh"):
                apps[k]["sh"] = old[k]["sh"]
        elif k in old:
            apps[k] = old[k]
    # ekran goruntuleri: her uygulama icin bir kez
    order_path = os.path.join(OUT, "shot_index.json")
    try:
        order = json.load(open(order_path, encoding="utf-8"))
    except Exception:
        order = {"ids": [], "miss": []}
    pos = {u: i for i, u in enumerate(order["ids"])}
    miss = set(order.get("miss", []))
    todo = []
    for k, v in apps.items():
        if v.get("sh") is None and v.get("ss"):
            for j, u in enumerate(v["ss"]):
                sid = "%s#%d" % (k, j)
                if sid not in pos and sid not in miss:
                    todo.append((sid, u))
    t0 = time.time()
    with ThreadPoolExecutor(32) as ex:
        ims = list(ex.map(lambda t: fetch_shot(t[1]), todo))
    add = []
    for (sid, _), im in zip(todo, ims):
        if im is None:
            miss.add(sid)
        else:
            pos[sid] = len(order["ids"]); order["ids"].append(sid); add.append((pos[sid], im))
    for si in sorted({i // SPER for i, _ in add}):
        p = os.path.join(OUT, "ic", "s-%d.webp" % si)
        n = min(SPER, len(order["ids"]) - si * SPER)
        sheet = Image.new("RGB", (SCOLS * SW, ((n + SCOLS - 1) // SCOLS) * SH), (24, 24, 28))
        if os.path.exists(p):
            sheet.paste(Image.open(p).convert("RGB"), (0, 0))
        for i, im in add:
            if i // SPER == si:
                j = i % SPER
                sheet.paste(im, ((j % SCOLS) * SW, (j // SCOLS) * SH))
        sheet.save(p, "WEBP", quality=55, method=4)
    order["miss"] = sorted(miss)
    json.dump(order, open(order_path, "w", encoding="utf-8"), separators=(",", ":"))
    for k, v in apps.items():
        if v.get("sh") is None and v.get("ss"):
            got = [pos["%s#%d" % (k, j)] for j in range(len(v["ss"])) if "%s#%d" % (k, j) in pos]
            if got or all("%s#%d" % (k, j) in miss for j in range(len(v["ss"]))):
                v["sh"] = [["s-%d" % (i // SPER), i % SPER] for i in got]
    sheets = {}
    for i in range(len(order["ids"])):
        n = "s-%d" % (i // SPER)
        sheets[n] = sheets.get(n, 0) + 1
    out = {"sw": SW, "sh": SH, "cols": SCOLS, "sheets": sheets,
           # ss (adresler) yalnizca ekran goruntusu henuz paketlenmemisse tutulur
           "apps": {k: {kk: vv for kk, vv in v.items() if kk != "icon" and not (kk == "ss" and v.get("sh") is not None)} for k, v in apps.items()}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"store: {len(apps)} uygulama, {len(info)} yenilendi, {len(add)} yeni ekran goruntusu ({time.time()-t0:.0f} sn), paket {len(sheets)}")
    return sheets


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    feed = json.load(open(SRC, encoding="utf-8"))
    recs = feed.get("records") or []
    if not recs:
        raise SystemExit("kayit yok; art/ guncellenmedi")
    os.makedirs(os.path.join(OUT, "ic"), exist_ok=True)
    pc_of = lambda r: ""  # yayinci ulkesi 17.12.2026 kapatildi (publisher_countries kullanilmiyor)

    # onceki eslesme: gun -> (kimlik sirasi, sayfa adlari), kimlik -> (sh, ix)
    prev_day, prev_pos = {}, {}
    try:
        old = json.load(open(os.path.join(OUT, "data.json"), encoding="utf-8"))
        for r in old.get("records", []):
            if "id" in r and "sh" in r:
                prev_day.setdefault(r["d"], []).append((r["p"], r["id"]))
                prev_pos[(r["p"], r["id"])] = (r["sh"], r["ix"])
    except Exception:
        pass

    by_day = {}
    for r in recs:
        by_day.setdefault(r["released"], []).append(r)
    out, sheets, rebuilt, t0 = [], {}, [], time.time()
    for day in sorted(by_day, reverse=True):
        rs = sorted(by_day[day], key=lambda r: ("i" if r["platform"] == "iOS" else "a", str(r["id"])))
        ids = [("i" if r["platform"] == "iOS" else "a", str(r["id"])) for r in rs]
        tag = day.replace("-", "")
        same = sorted(prev_day.get(day, [])) == sorted(ids) and all(
            prev_pos[k][0] == "" or os.path.exists(os.path.join(OUT, "ic", prev_pos[k][0] + ".webp")) for k in ids if k in prev_pos)
        if same:
            pos = {k: prev_pos[k] for k in ids}
        else:
            rebuilt.append(day)
            with ThreadPoolExecutor(32) as ex:
                ims = list(ex.map(lambda r: fetch(r.get("icon")), rs))
            for f in glob.glob(os.path.join(OUT, "ic", tag + "-*.webp")):
                os.remove(f)
            pos, good = {}, []
            for k, im in zip(ids, ims):
                if im is None:
                    pos[k] = ("", -1)
                else:
                    pos[k] = ("%s-%d" % (tag, len(good) // PER), len(good) % PER)
                    good.append(im)
            for si in range(0, len(good), PER):
                chunk = good[si:si + PER]
                rows = (len(chunk) + COLS - 1) // COLS
                sheet = Image.new("RGB", (COLS * PX, rows * PX), (238, 238, 238))
                for j, im in enumerate(chunk):
                    sheet.paste(im, ((j % COLS) * PX, (j // COLS) * PX))
                sheet.save(os.path.join(OUT, "ic", "%s-%d.webp" % (tag, si // PER)), "WEBP", quality=QUAL, method=4)
        for r, k in zip(rs, ids):
            sh, ix = pos[k]
            if sh:
                sheets[sh] = sheets.get(sh, 0) + 1
            out.append({"id": k[1], "d": day, "p": k[0], "c": [c.lower() for c in (r.get("cats") or [])],
                        "n": r.get("name") or "", "a": r.get("artist") or "", "u": r.get("url") or "",
                        "au": r.get("artist_url") or "", "m": r.get("market") or "",
                        "t": 1 if r.get("tracked") else 0, "st": r.get("status") or "",
                        "up": r.get("updates") or 0, "rl": r.get("relaunch_of") or "", "pc": pc_of(r),
                        "sh": sh, "ix": ix})
    rsheets, rk = build_ranks()
    csheets, cr = build_creatives()
    skeys = ["i:" + a["id"] for a in (rk or {}).get("apps", [])]
    skeys += ["i:" + a["id"] for a in ((cr or {}).get("ads") or {}).get("apps", [])]
    try:
        skeys += [g["p"] + ":" + str(g["id"]) for g in json.load(open(os.path.join(OUT, "watch.json"), encoding="utf-8")).get("games", [])]
    except Exception:
        pass
    skeys += [r["p"] + ":" + str(r["id"]) for r in out if r.get("t")]
    try:
        ssheets = build_store(skeys)
    except Exception as e:
        print("store atlandi:", e)
        ssheets = None
    # artik kullanilmayan paketleri sil (eski NN.webp duzeni dahil)
    for f in glob.glob(os.path.join(OUT, "ic", "*.webp")):
        b = os.path.basename(f)[:-5]
        if b not in sheets and b not in rsheets and b not in csheets and not (b.startswith("s-") and (ssheets is None or b in ssheets)):
            os.remove(f)
    data = {"generated": feed.get("generated", ""), "new_days": feed.get("new_days", 30),
            "follow_days": feed.get("follow_days", 90), "px": PX, "per": PER, "cols": COLS,
            "sheets": sheets, "records": out}
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    man = {"data.json": sha(os.path.join(OUT, "data.json"))}
    for sh in sorted(sheets):
        man["ic/%s.webp" % sh] = sha(os.path.join(OUT, "ic", sh + ".webp"))
    if rk:
        if rk.get("has_ranks"):
            man["ranks.json"] = sha(os.path.join(OUT, "ranks.json"))
        man["watch.json"] = sha(os.path.join(OUT, "watch.json"))
        for sh in sorted(rsheets):
            man["ic/%s.webp" % sh] = sha(os.path.join(OUT, "ic", sh + ".webp"))
    if cr:
        man["creatives.json"] = sha(os.path.join(OUT, "creatives.json"))
        for sh in sorted(csheets):
            man["ic/%s.webp" % sh] = sha(os.path.join(OUT, "ic", sh + ".webp"))
    if ssheets is not None and os.path.exists(os.path.join(OUT, "store.json")):
        man["store.json"] = sha(os.path.join(OUT, "store.json"))
        for sh in sorted(ssheets):
            man["ic/%s.webp" % sh] = sha(os.path.join(OUT, "ic", sh + ".webp"))
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": data["generated"], "files": man}, f, indent=1)
    size = sum(os.path.getsize(os.path.join(OUT, "ic", s + ".webp")) for s in sheets) / 1048576
    print(f"{len(out)} kayit, {len(sheets)} paket ({size:.1f} MB), yeniden uretilen gun: {len(rebuilt)} {rebuilt[:10]}, {time.time()-t0:.0f} sn")


if __name__ == "__main__":
    main()
