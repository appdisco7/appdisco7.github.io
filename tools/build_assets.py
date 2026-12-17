#!/usr/bin/env python3
"""AppDisco artifact verisi: index.html -> art/data.json + art/ic/NN.webp ikon paketleri.

GitHub Actions'ta (appdisco7/appdisco7.github.io, assets.yml) calisir. Pillow gerekir.
Cikti art/ klasorune yazilir; Claude'un gunluk gorevi bu klasoru artifact'a tasir.
"""
import html, json, os, re, sys, io, time, glob
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from PIL import Image

SRC = sys.argv[1] if len(sys.argv) > 1 else "index.html"
OUT = sys.argv[2] if len(sys.argv) > 2 else "art"
PX = 96            # ikon kenari (px)
PER = 256          # paket basina ikon (16x16)
COLS = 16
QUAL = int(os.environ.get("ICON_QUALITY", "60"))
BUDGET = 45 * 1024 * 1024   # tum paketler icin ust sinir (artifact cagri siniri 64 MB)
OFFLINE = os.environ.get("ICON_OFFLINE")  # test: ikon indirme yerine renkli kare


def flag2cc(f):
    cps = [ord(c) - 0x1F1E6 + 65 for c in f if 0x1F1E6 <= ord(c) <= 0x1F1FF]
    return "".join(map(chr, cps)) if len(cps) == 2 else ""


def parse(s):
    upd = re.search(r"Son guncelleme: ([^<]+)", s).group(1).strip()
    recs = []
    for sec in re.finditer(r'<section class="day" data-date="([\d-]+)">(.*?)</section>', s, re.S):
        d, body = sec.group(1), sec.group(2)
        for c in re.finditer(r'<div class="card([^"]*)" data-plat="(\w+)" data-cats="([^"]*)"[^>]*>(.*?)</a></div>', body, re.S):
            cls, plat, cats, inner = c.groups()

            def g(p):
                m = re.search(p, inner, re.S)
                return html.unescape(m.group(1)) if m else ""
            recs.append({
                "d": d, "p": "i" if plat == "ios" else "a", "c": cats.split(),
                "n": g(r'class="nm" title="([^"]*)"'), "a": g(r'class="pub"[^>]*title="([^"]*)"'),
                "u": g(r'class="ic" href="([^"]*)"'), "au": g(r'class="pub" href="([^"]*)"'),
                "i": g(r'<img[^>]*src="([^"]*)"'), "m": flag2cc(g(r'class="flag">([^<]*)<')),
                "t": 1 if "tracked" in cls else 0, "nw": 1 if "new" in cls.split() else 0,
            })
    return upd, recs


def small_url(u):
    u = re.sub(r"/\d+x\d+bb\.(jpg|png|webp)$", "/%dx%dbb.jpg" % (PX, PX), u)   # App Store
    u = re.sub(r"=s\d+$", "=s%d" % PX, u)                                        # Google Play
    return u


def fetch(u):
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


def main():
    s = open(SRC, encoding="utf-8").read()
    upd, recs = parse(s)
    if not recs:
        raise SystemExit("kayit yok; art/ guncellenmedi")
    # sayfadaki siralama: yeni gun ustte, takip edilen once, isim
    recs.sort(key=lambda r: (-int(r["d"].replace("-", "")), -r["t"], r["n"].casefold()))

    t0 = time.time()
    with ThreadPoolExecutor(32) as ex:
        ims = list(ex.map(lambda r: fetch(r["i"]) if r["i"] else None, recs))
    ok = sum(1 for x in ims if x is not None)
    print(f"ikon: {ok}/{len(recs)} indirildi, {time.time()-t0:.0f} sn")

    os.makedirs(os.path.join(OUT, "ic"), exist_ok=True)
    for f in glob.glob(os.path.join(OUT, "ic", "*.webp")):
        os.remove(f)
    k = 0
    for r, im in zip(recs, ims):
        r["s"] = -1
        if im is not None:
            r["s"] = k
            k += 1
    good = [im for im in ims if im is not None]
    q = QUAL
    while True:
        blobs = []
        for si in range(0, len(good), PER):
            chunk = good[si:si + PER]
            rows = (len(chunk) + COLS - 1) // COLS
            sheet = Image.new("RGB", (COLS * PX, rows * PX), (238, 238, 238))
            for j, im in enumerate(chunk):
                sheet.paste(im, ((j % COLS) * PX, (j // COLS) * PX))
            b = io.BytesIO()
            sheet.save(b, "WEBP", quality=q, method=4)
            blobs.append(b.getvalue())
        total = sum(map(len, blobs))
        if total <= BUDGET or q <= 30:
            break
        q -= 10
    for n, b in enumerate(blobs):
        open(os.path.join(OUT, "ic", "%02d.webp" % n), "wb").write(b)
    for r in recs:
        r.pop("i", None)
    meta = {"generated": upd, "px": PX, "per": PER, "cols": COLS, "sheets": len(blobs),
            "records": recs}
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(recs)} kayit, {len(blobs)} paket, {total/1048576:.1f} MB (kalite {q}), guncelleme {upd}")


if __name__ == "__main__":
    main()
