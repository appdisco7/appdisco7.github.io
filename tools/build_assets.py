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

SRC = sys.argv[1] if len(sys.argv) > 1 else "feed.json"
OUT = sys.argv[2] if len(sys.argv) > 2 else "art"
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


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    feed = json.load(open(SRC, encoding="utf-8"))
    recs = feed.get("records") or []
    if not recs:
        raise SystemExit("kayit yok; art/ guncellenmedi")
    os.makedirs(os.path.join(OUT, "ic"), exist_ok=True)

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
                        "up": r.get("updates") or 0, "rl": r.get("relaunch_of") or "",
                        "sh": sh, "ix": ix})
    # artik kullanilmayan paketleri sil (eski NN.webp duzeni dahil)
    for f in glob.glob(os.path.join(OUT, "ic", "*.webp")):
        if os.path.basename(f)[:-5] not in sheets:
            os.remove(f)
    data = {"generated": feed.get("generated", ""), "new_days": feed.get("new_days", 30),
            "follow_days": feed.get("follow_days", 90), "px": PX, "per": PER, "cols": COLS,
            "sheets": sheets, "records": out}
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    man = {"data.json": sha(os.path.join(OUT, "data.json"))}
    for sh in sorted(sheets):
        man["ic/%s.webp" % sh] = sha(os.path.join(OUT, "ic", sh + ".webp"))
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": data["generated"], "files": man}, f, indent=1)
    size = sum(os.path.getsize(os.path.join(OUT, "ic", s + ".webp")) for s in sheets) / 1048576
    print(f"{len(out)} kayit, {len(sheets)} paket ({size:.1f} MB), yeniden uretilen gun: {len(rebuilt)} {rebuilt[:10]}, {time.time()-t0:.0f} sn")


if __name__ == "__main__":
    main()
