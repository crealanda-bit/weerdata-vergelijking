# Dagwaarden per model op het Benelux-raster (0,25 graad), uit je eigen weerdata-sites.
import calendar, json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import numpy as np

SITE = os.environ.get("SITE", "")
BASIS = os.environ.get("BASIS", "https://crealanda-bit.github.io/")
BRONNEN = {"ecmwf": "weerdata", "gfs": "weerdata-gfs", "icon": "weerdata-icon",
           "gem": "weerdata-gem"}
NL = ZoneInfo("Europe/Amsterdam")

def get(url):
    for poging in range(3):
        try:
            return urllib.request.urlopen(url, timeout=60).read()
        except Exception:
            if poging == 2: raise
            time.sleep(3)

def model(repo, idx, dagen):
    basis = BASIS + repo + "/"
    run = calendar.timegm(time.strptime(idx["run"][:13], "%Y-%m-%dT%H"))
    stappen = idx["stappen"]
    r = idx["gebieden"]["benelux"]
    n = r["ny"] * r["nx"]
    tijden = [datetime.fromtimestamp(run + s * 3600, NL) for s in stappen]
    duur = [s - stappen[i - 1] if i else 0 for i, s in enumerate(stappen)]
    nodig = [i for i, t in enumerate(tijden) if dagen[0] - timedelta(1) <= t.date() <= dagen[-1] + timedelta(1)]

    def lees(p):
        if p not in idx["parameters"]: return None
        schaal = idx["parameters"][p]["schaal"]
        def een(i):
            w = np.frombuffer(get(f"{basis}d/benelux/{p}/{stappen[i]:03d}.bin?v={idx['binnen']}"), "<i2")
            return i, np.where(w == -32768, np.nan, w / schaal)
        with ThreadPoolExecutor(8) as pool:
            return dict(pool.map(een, nodig))

    uit = {}
    def dag(naam, velden, kies, doe, minimaal, factor=1):
        if velden is None: return
        rijen = []
        for nr, d in enumerate(dagen):
            ix = [i for i in nodig if kies(i, d)]
            # vandaag is al deels voorbij, daar is minder genoeg
            if not ix or sum(duur[i] for i in ix) < (min(minimaal, 12) if nr == 0 else minimaal):
                rijen.append(None); continue
            w = doe(np.stack([velden[i] for i in ix]), axis=0) * factor
            rijen.append([None if np.isnan(x) else int(round(float(x) * 10)) for x in w])
        uit[naam] = rijen

    # een som hoort bij het midden van de tijdstap, de rest bij het tijdstip zelf
    midden = lambda i, d: (tijden[i] - timedelta(hours=duur[i] / 2)).date() == d
    moment = lambda i, d: tijden[i].date() == d
    nacht = lambda i, d: (tijden[i].date() == d and tijden[i].hour >= 18) or \
                         (tijden[i].date() == d + timedelta(1) and tijden[i].hour < 8)
    t = lees("temperatuur")
    dag("neer", lees("neerslag"), midden, np.sum, 20)
    dag("snow", lees("sneeuw"), midden, np.sum, 20, 0.7)  # mm water -> cm sneeuw
    dag("wind", lees("wind"), moment, np.max, 20)
    dag("gust", lees("windstoten"), moment, np.max, 20)
    dag("temp", t, moment, np.max, 20)
    dag("tmin", t, moment, np.min, 20)
    dag("vorst", t, nacht, np.min, 10)
    return dict(run=idx["run"], v=uit), r

def main():
    vandaag = datetime.now(NL).date()
    dagen = [vandaag + timedelta(i) for i in range(8)]
    idx = {m: json.loads(get(f"{BASIS}{repo}/index.json?t={int(time.time())}")) for m, repo in BRONNEN.items()}
    bron = str(vandaag) + " " + " ".join(i["binnen"] for i in idx.values())
    try: oud = json.loads(get(f"{SITE}/vergelijking.json?t={int(time.time())}"))
    except Exception: oud = None
    nieuw = not oud or oud["bron"] != bron
    if nieuw:
        uit = dict(bron=bron, t=[str(d) for d in dagen], m={})
        for m, repo in BRONNEN.items():
            uit["m"][m], uit["raster"] = model(repo, idx[m], dagen)
            print(m, "klaar:", ", ".join(uit["m"][m]["v"]), flush=True)
        os.makedirs("site", exist_ok=True)
        with open("site/vergelijking.json", "w") as f:
            json.dump(uit, f, separators=(",", ":"))
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write(f"nieuw={'ja' if nieuw else 'nee'}\n")

main()
