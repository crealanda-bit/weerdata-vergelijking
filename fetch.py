# GEM (GDPS 15 km, Environment and Climate Change Canada), zelfde formaat als GFS.
import calendar, json, os, re, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import eccodes as ec

SITE = os.environ.get("SITE", "")
VERSIE = 2
LEEG = -32768
BASIS = "https://dd.weather.gc.ca"
STAPPEN = list(range(0, 145, 3)) + list(range(150, 241, 6))

# zelfde rasters als GFS: (noord, zuid, west, oost, stap in graden)
GEBIEDEN = {"groot": (80, 20, -80, 40, 1.0), "benelux": (55, 48, 1, 10, 0.25)}

# sleutel: patroon voor de naam tussen "MSC_GDPS_" en "_LatLon"
VELDEN = {
    "msl": r"Pressure_MSL",
    "gh500": r"GeopotentialHeight_IsbL-0500",
    "t2m": r"AirTemp_AGL-2m",
    "d2m": r"DewPoint(Temp)?_AGL-2m",
    "dd2m": r"DewPointDepression_AGL-2m",
    "tp": r"Precip-Accum_Sfc",
    "u10": r"WindU_AGL-10m",
    "v10": r"WindV_AGL-10m",
    "stoot": r"(WindGust|WindGust-Max|GustSpeed)_AGL-10m",
    "tcc": r"TotalCloudCover_Sfc",
    "cape": r"(MU|SB)?CAPE[A-Za-z-]*_.+",
    "pwat": r"(PrecipitableWater|TotalPrecipitableWater)_.+",
    "t850": r"AirTemp_IsbL-0850",
    "u300": r"WindU_IsbL-0300",
    "v300": r"WindV_IsbL-0300",
    "vis": r"Visibility_.+",
}

# naam: (titel, eenheid, schaal, benodigde velden)
PARAMETERS = {
    "temperatuur": ("Temperatuur", "°C", 10, ["t2m"]),
    "dauwpunt": ("Dauwpunt", "°C", 10, ["d2m"]),
    "neerslag": ("Neerslag per tijdstap", "mm", 10, ["tp"]),
    # zelf berekend: neerslag die bij vorst of net erboven valt (mm water)
    "sneeuw": ("Sneeuw per tijdstap", "mm", 10, ["tp", "t2m"]),
    "wind": ("Wind", "km/u", 10, ["u10", "v10"]),
    "windrichting": ("Windrichting", "°", 1, ["u10", "v10"]),
    "windstoten": ("Windstoten", "km/u", 10, ["stoot"]),
    "bewolking": ("Bewolking", "%", 1, ["tcc"]),
    "onweer": ("Onweersenergie (CAPE)", "J/kg", 1, ["cape"]),
    "vocht": ("Vocht in de lucht", "mm", 10, ["pwat"]),
    "temp850": ("Temperatuur op 1,5 km", "°C", 10, ["t850"]),
    "straalstroom": ("Straalstroom", "km/u", 10, ["u300", "v300"]),
    "zicht": ("Zicht", "m", 1, ["vis"]),
}


# polair- en vortexkaart: heel rond, 90 t/m 10 graden N (om de 5), lengte om de 15
P_LAT = list(range(90, 9, -5))
P_LON = list(range(0, 360, 15))
P_VELDEN = [("msl", None), ("gh", 500), ("gh", 100), ("gh", 50)]


def schrijf_pool(velden, stappen):
    """velden: {(code, vlak, stap): raster}. Geeft de stappen die compleet zijn."""
    os.makedirs("site/pool", exist_ok=True)
    klaar = []
    for s in stappen:
        if all((c, v, s) in velden for c, v in P_VELDEN):
            delen = [velden[(c, v, s)] / (10 if c == "msl" else 1) for c, v in P_VELDEN]
            with open(f"site/pool/{s:03d}.bin", "wb") as f:
                f.write(b"".join(int16(d) for d in delen))
            klaar.append(s)
    return klaar


P_EXTRA = {"gh100": r"GeopotentialHeight_IsbL-0100",
           "gh50": r"GeopotentialHeight_IsbL-0050"}
P_NAAM = {"msl": ("msl", None), "gh500": ("gh", 500),
          "gh100": ("gh", 100), "gh50": ("gh", 50)}


def get(url):
    for poging in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "weerdata-gem"})
            return urllib.request.urlopen(req, timeout=60).read()
        except Exception as e:
            if poging == 2 or getattr(e, "code", 0) == 404:
                raise
            time.sleep(5 * (poging + 1))


def map_url(t, s):
    d, u = time.strftime("%Y%m%d %H", time.gmtime(t)).split()
    return f"{BASIS}/{d}/WXO-DD/model_gdps/15km/{u}/{s:03d}/"


def lijst(t, s):
    """Alle bestanden van een tijdstap: {naam: bestandsnaam}."""
    try:
        html = get(map_url(t, s)).decode("utf-8", "replace")
    except Exception as e:
        if getattr(e, "code", 0) != 404:
            print("Lijst mislukt:", s, e)
        return {}
    return {m.group(2): m.group(1) for m in re.finditer(
        r'href="([^"]*MSC_GDPS_([^"]+?)_LatLon[^"]*\.grib2)"', html)}


def kies(namen):
    uit = {}
    for sleutel, patroon in VELDEN.items():
        passend = sorted((n for n in namen if re.fullmatch(patroon, n)), key=len)
        if passend:
            uit[sleutel] = passend[0]
    return uit


def nieuwste():
    """Nieuwste run, de veldnamen en de stappen die compleet online staan."""
    nu = int(time.time()) // 43200 * 43200
    for t in range(nu, nu - 4 * 43200, -43200):
        if not lijst(t, 6):
            continue
        # namen uit de vorige (complete) run, zodat er niets wegvalt
        voorbeeld = lijst(t - 43200, 6) or lijst(t, 6)
        namen = kies(voorbeeld)
        print("Alle namen:", ", ".join(sorted(voorbeeld)))
        print("Gekozen:", namen)

        def compleet(s):
            aanwezig = lijst(t, s)
            # sommige velden bestaan niet op stap 0
            return all(n in aanwezig for n in namen.values())

        if not compleet(6):
            continue
        laag, hoog = STAPPEN.index(6), len(STAPPEN) - 1
        while laag < hoog:
            mid = (laag + hoog + 1) // 2
            if compleet(STAPPEN[mid]):
                laag = mid
            else:
                hoog = mid - 1
        return t, namen, STAPPEN[:laag + 1]
    raise SystemExit("Geen complete GEM-run gevonden")


def naar_gebieden(data):
    """GRIB-bericht omzetten naar de twee rasters van de kaart."""
    g = ec.codes_new_from_message(data)
    nx, ny = ec.codes_get(g, "Ni"), ec.codes_get(g, "Nj")
    lat0 = ec.codes_get(g, "latitudeOfFirstGridPointInDegrees")
    lon0 = ec.codes_get(g, "longitudeOfFirstGridPointInDegrees")
    dx = ec.codes_get(g, "iDirectionIncrementInDegrees")
    dy = ec.codes_get(g, "jDirectionIncrementInDegrees")
    if not ec.codes_get(g, "jScansPositively"):
        dy = -dy
    ec.codes_set(g, "missingValue", 1e30)
    w = ec.codes_get_values(g).reshape(ny, nx)
    ec.codes_release(g)
    w = np.where(w > 1e29, np.nan, w)

    uit = {}
    roosters = {naam: (np.arange(n, z - stap / 2, -stap),
                       np.arange(west, oost + stap / 2, stap))
                for naam, (n, z, west, oost, stap) in GEBIEDEN.items()}
    roosters["pool"] = (np.array(P_LAT, float), np.array(P_LON, float))
    for naam, (lat, lon) in roosters.items():
        fy = np.clip((lat - lat0) / dy, 0, ny - 1)
        fx = ((lon - lon0) % 360) / dx
        y0 = np.minimum(np.floor(fy).astype(int), ny - 2)
        x0 = np.floor(fx).astype(int) % nx
        x1 = (x0 + 1) % nx
        wy = (fy - y0)[:, None]
        wx = (fx - np.floor(fx))[None, :]
        boven = w[np.ix_(y0, x0)] * (1 - wx) + w[np.ix_(y0, x1)] * wx
        onder = w[np.ix_(y0 + 1, x0)] * (1 - wx) + w[np.ix_(y0 + 1, x1)] * wx
        uit[naam] = (boven * (1 - wy) + onder * wy).astype("float32")
    return uit


def stap(t, namen, s):
    aanwezig = lijst(t, s)
    uit = {}
    for sleutel, n in namen.items():
        if n in aanwezig:
            bestand = aanwezig[n].split("/")[-1]
            uit[sleutel] = naar_gebieden(get(map_url(t, s) + bestand))
    if s % 12 == 0:
        for sleutel, patroon in P_EXTRA.items():
            n = next((n for n in aanwezig if re.fullmatch(patroon, n)), None)
            if n:
                bestand = aanwezig[n].split("/")[-1]
                uit[sleutel] = naar_gebieden(get(map_url(t, s) + bestand))
    print("stap", s, flush=True)
    return uit


def int16(waarden):
    w = np.where(np.isfinite(waarden), np.round(waarden), LEEG)
    return np.clip(w, LEEG, 32767).astype("<i2").tobytes()


def reken(p, v):
    if p in ("temperatuur", "dauwpunt", "temp850"):
        return v[0] - 273.15
    if p in ("wind", "straalstroom"):
        return np.hypot(v[0], v[1]) * 3.6
    if p == "windrichting":
        return (270 - np.degrees(np.arctan2(v[1], v[0]))) % 360
    if p == "windstoten":
        return v[0] * 3.6
    if p == "neerslag":  # opgeteld vanaf de start van de run
        return np.maximum(np.diff(v[0], axis=0, prepend=v[0][:1]), 0)
    if p == "sneeuw":
        mm = np.maximum(np.diff(v[0], axis=0, prepend=v[0][:1]), 0)
        # gemiddelde temperatuur van begin en eind van de tijdstap
        t = (v[1] + np.concatenate([v[1][:1], v[1][:-1]])) / 2 - 273.15
        sneeuw = np.where(t <= 0.5, mm, 0)
        return np.where(np.isfinite(t) & np.isfinite(mm), sneeuw, np.nan)
    return v[0]


def vul_aan(oud, naam, stappen, klaar):
    """Stappen die nog niet binnen zijn komen uit de vorige run (van de eigen site)."""
    def tijd(r):
        return calendar.timegm(time.strptime(r[:13], "%Y-%m-%dT%H"))

    verschil = (tijd(naam) - tijd(oud["run"])) // 3600
    runs = oud.get("runs") or [oud["run"]] * len(oud["stappen"])
    kandidaten = [(h - verschil, h, r) for h, r in zip(oud["stappen"], runs)
                  if h - verschil > stappen[-1]]

    def paden(h):
        return [f"{h:03d}.bin"] + [f"d/{g}/{p}/{h:03d}.bin"
                                   for g in GEBIEDEN for p in klaar]

    def download(k):
        try:
            return k, [get(f"{SITE}/{p}?v={oud['binnen']}") for p in paden(k[1])]
        except Exception:
            return k, None

    alle, alle_runs, vorige = list(stappen), [naam] * len(stappen), stappen[-1]
    with ThreadPoolExecutor(8) as pool:
        for (nieuw, was, r), inhoud in pool.map(download, kandidaten):
            if inhoud is None:
                continue
            i = oud["stappen"].index(was)
            oude_duur = was - oud["stappen"][i - 1] if i else nieuw - vorige
            for pad, data in zip(paden(nieuw), inhoud):
                if "/neerslag/" in pad or "/sneeuw/" in pad:
                    w = np.frombuffer(data, "<i2").astype("float32")
                    w[w == LEEG] = np.nan
                    data = int16(w * (nieuw - vorige) / oude_duur)
                os.makedirs(os.path.dirname("site/" + pad), exist_ok=True)
                with open("site/" + pad, "wb") as f:
                    f.write(data)
            alle.append(nieuw)
            alle_runs.append(r)
            vorige = nieuw
    return alle, alle_runs


def main():
    t, namen, stappen = nieuwste()
    naam = time.strftime("%Y-%m-%dT%H:00Z", time.gmtime(t))
    eerste, vorig = None, None
    try:
        oud = json.loads(get(f"{SITE}/index.json?t={int(time.time())}"))
        # zonder sneeuw in de oude gegevens: alles opnieuw maken
        goed = (oud.get("versie") == VERSIE
                and "sneeuw" in oud.get("parameters", {}))
        if goed:
            vorig = oud
        if oud["run"] == naam:
            eerste = oud.get("eerste", oud.get("binnen"))
            if goed and oud.get("nieuw", 0) >= len(stappen):
                print("Geen nieuwe run:", naam)
                return False
    except Exception as e:
        print("Nog geen eerdere gegevens:", e)

    with ThreadPoolExecutor(8) as pool:
        data = list(pool.map(lambda s: stap(t, namen, s), stappen))

    def vorm(g):
        return data[1]["t2m"][g].shape

    def reeks(sleutel, g):
        leeg = np.full(vorm(g), np.nan, "float32")
        w = np.stack([d[sleutel][g] if sleutel in d else leeg for d in data])
        if sleutel == "tp":
            w[0] = 0
        return w

    # geen dauwpunt maar wel het verschil met de temperatuur? dan zelf rekenen
    if "d2m" not in namen and "dd2m" in namen:
        for d in data:
            if "dd2m" in d and "t2m" in d:
                d["d2m"] = {g: d["t2m"][g] - d["dd2m"][g] for g in GEBIEDEN}

    def schrijf(map_, i, inhoud):
        os.makedirs(map_, exist_ok=True)
        with open(f"{map_}/{stappen[i]:03d}.bin", "wb") as f:
            f.write(inhoud)

    msl, gh = reeks("msl", "groot"), reeks("gh500", "groot")
    if np.isnan(msl).any() or np.isnan(gh).any():
        raise SystemExit("drukkaart is niet compleet")
    for i in range(len(stappen)):
        schrijf("site", i, int16(msl[i] / 10) + int16(gh[i]))

    klaar = {}
    for p, (titel, eenheid, schaal, nodig) in PARAMETERS.items():
        if not all(c in data[1] for c in nodig):
            print("Overgeslagen:", p)
            continue
        for g in GEBIEDEN:
            w = reken(p, [reeks(c, g) for c in nodig])
            for i in range(len(stappen)):
                schrijf(f"site/d/{g}/{p}", i, int16(w[i] * schaal))
        klaar[p] = dict(titel=titel, eenheid=eenheid, schaal=schaal)

    gebieden = {g: dict(lat=[n, z], lon=[w, o], ny=vorm(g)[0], nx=vorm(g)[1])
                for g, (n, z, w, o, _) in GEBIEDEN.items()}
    alle_stappen, runs = list(stappen), [naam] * len(stappen)
    if vorig:
        alle_stappen, runs = vul_aan(vorig, naam, stappen, klaar)
    binnen = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())
    info = dict(run=naam, binnen=binnen, eerste=eerste or binnen, versie=VERSIE,
                stappen=alle_stappen, runs=runs, nieuw=len(stappen),
                **gebieden["groot"], gebieden=gebieden, parameters=klaar)
    wil = [s for s in stappen if s % 12 == 0 and s <= 240]
    velden = {(*P_NAAM[k], s): v["pool"] for s, d in zip(stappen, data)
              for k, v in d.items() if k in P_NAAM}
    info["pool"] = dict(stappen=schrijf_pool(velden, wil))
    with open("site/index.json", "w") as f:
        json.dump(info, f, ensure_ascii=False)
    print("Klaar:", naam, len(klaar), "parameters:", ", ".join(klaar))
    return True


if __name__ == "__main__":
    nieuw = main()
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write(f"nieuw={'ja' if nieuw else 'nee'}\n")
