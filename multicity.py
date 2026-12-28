#!/usr/bin/env python3
"""multicity.py - cheapest multi-city / open-jaw itineraries from separate one-way tickets.

Fixed origin and final return. Pick N of M candidate cities, each with a minimum
(and optional maximum) number of nights, inside a date window.

Method (never searches whole itineraries):
  1. Calendar matrix: one Ignav "cheapest-dates" request per city pair and per
     31-day window gives the lowest one-way fare for every departure date.
  2. Combine: a dynamic program scores every subset, every order and every date
     combination against that matrix and ranks the cheapest.
  3. Verify: for the top itineraries, each leg is searched exactly (Ignav one-way)
     to get the real airline, flight times and price, then re-ranked.
  4. Optional booking links for the verified top itineraries.

Python 3.8+ standard library only. Needs IGNAV_API_KEY in the environment for live
searches. Prices are never invented: if the API fails, the script says so.
"""
import argparse, csv, datetime as dt, hashlib, io, itertools, json, os, sys, threading, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://ignav.com/api"
VERSION = "1.0.0"
D = dt.date


# ----------------------------------------------------------------- config
def parse_date(s):
    return D.fromisoformat(str(s))


def load_config(args):
    cfg = {}
    if args.config:
        with open(args.config, encoding="utf-8") as f:
            cfg = json.load(f)
    over = {
        "origin": args.origin, "candidates": args.candidates, "visit": args.visit,
        "min_nights": args.min_nights, "max_nights": args.max_nights,
        "earliest_departure": args.earliest, "latest_return": args.latest,
        "adults": args.adults, "cabin": args.cabin, "max_stops": args.max_stops,
        "checked_bags": args.checked_bags, "market": args.market,
    }
    for k, v in over.items():
        if v is not None:
            cfg[k] = v
    if isinstance(cfg.get("candidates"), str):
        cfg["candidates"] = [c.strip() for c in cfg["candidates"].split(",") if c.strip()]
    c = {
        "origin": str(cfg.get("origin", "")).upper(),
        "return_to": str(cfg.get("return_to") or cfg.get("origin", "")).upper(),
        "candidates": [x.upper() for x in cfg.get("candidates", [])],
        "must_include": [x.upper() for x in cfg.get("must_include", [])],
        "visit": cfg.get("visit"),
        "min_nights": cfg.get("min_nights", 3),
        "max_nights": cfg.get("max_nights", 7),
        "earliest_departure": cfg.get("earliest_departure"),
        "latest_departure": cfg.get("latest_departure"),
        "latest_return": cfg.get("latest_return"),
        "max_trip_days": cfg.get("max_trip_days"),
        "first_leg_overnight_days": int(cfg.get("first_leg_overnight_days", 1)),
        "adults": int(cfg.get("adults", 1)), "children": int(cfg.get("children", 0)),
        "cabin": cfg.get("cabin", "economy"), "max_stops": cfg.get("max_stops", 1),
        "checked_bags": int(cfg.get("checked_bags", 0)), "carry_on_bags": int(cfg.get("carry_on_bags", 0)),
        "market": str(cfg.get("market", "BR")).upper(),
    }
    errs = []
    if len(c["origin"]) != 3: errs.append("origin must be a 3-letter IATA code")
    if len(c["candidates"]) < 2: errs.append("need at least 2 candidate cities")
    if not c["visit"]: c["visit"] = min(3, len(c["candidates"]))
    c["visit"] = int(c["visit"])
    if not 1 <= c["visit"] <= len(c["candidates"]): errs.append("visit must be between 1 and the number of candidates")
    if not (c["earliest_departure"] and c["latest_return"]): errs.append("earliest_departure and latest_return are required (YYYY-MM-DD)")
    # per-city nights: int or {"FCO": 3, ...}
    mn, mx = c["min_nights"], c["max_nights"]
    c["min_n"] = {x: int(mn.get(x, mn.get("default", 2)) if isinstance(mn, dict) else mn) for x in c["candidates"]}
    c["max_n"] = {x: int(mx.get(x, mx.get("default", 14)) if isinstance(mx, dict) else mx) for x in c["candidates"]}
    for x in c["candidates"]:
        if c["max_n"][x] < c["min_n"][x]: errs.append(f"max_nights < min_nights for {x}")
    for x in c["must_include"]:
        if x not in c["candidates"]: errs.append(f"must_include city {x} is not a candidate")
    if errs:
        sys.exit("Config error: " + "; ".join(errs))
    c["e"] = parse_date(c["earliest_departure"])
    c["l"] = parse_date(c["latest_return"])
    c["ld"] = parse_date(c["latest_departure"]) if c["latest_departure"] else c["l"]
    if c["l"] <= c["e"]: sys.exit("Config error: latest_return must be after earliest_departure")
    return c


# ----------------------------------------------------------------- planning
def pair_ranges(c):
    """Date range each directed pair could possibly be flown on."""
    o, r, k = c["origin"], c["return_to"], c["visit"]
    mins = sorted(c["min_n"].values())
    least = lambda n: sum(mins[:n])  # smallest possible total nights for n stays
    off = c["first_leg_overnight_days"]
    rng = {}
    for x in c["candidates"]:
        # outbound: depart early enough to fit k stays before latest_return
        rng[(o, x)] = (c["e"], min(c["ld"], c["l"] - dt.timedelta(days=least(k) + off)))
        rng[(x, r)] = (c["e"] + dt.timedelta(days=least(k) + off), c["l"])
        for y in c["candidates"]:
            if x != y:
                rng[(x, y)] = (c["e"] + dt.timedelta(days=least(1) + off),
                               c["l"] - dt.timedelta(days=least(1)))
    return {p: v for p, v in rng.items() if v[0] <= v[1]}


def windows(a, b):
    out, s = [], a
    while s <= b:
        e = min(b, s + dt.timedelta(days=30))
        out.append((s, e)); s = e + dt.timedelta(days=1)
    return out


def plan_calendar(c):
    return [(p, w) for p, (a, b) in sorted(pair_ranges(c).items()) for w in windows(a, b)]


# ----------------------------------------------------------------- API client
class Ignav:
    def __init__(self, key, cache_dir, workers=4, min_interval=0.25, budget=300, offline=False):
        self.key, self.cache_dir, self.workers, self.min_interval = key, cache_dir, workers, min_interval
        self.budget, self.offline = budget, offline
        self.calls = self.ok = self.cached = self.failed = 0
        self.lock, self.last = threading.Lock(), 0.0
        self.errors = []
        self.base = API + "/fares"
        os.makedirs(cache_dir, exist_ok=True)

    def auth_headers(self):
        return {"X-Api-Key": self.key}

    def _cache_path(self, endpoint, body):
        h = hashlib.sha256(json.dumps([endpoint, body], sort_keys=True).encode()).hexdigest()[:24]
        return os.path.join(self.cache_dir, f"{endpoint}-{h}.json")

    def post(self, endpoint, body, ttl_min=30):
        path = self._cache_path(endpoint, body)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                hit = json.load(f)
            age = time.time() - hit.get("_saved", 0)
            if age < ttl_min * 60 or self.offline:
                with self.lock: self.cached += 1
                return hit["data"]
        if self.offline:
            raise RuntimeError("not in cache (offline mode)")
        if not self.key:
            raise RuntimeError("IGNAV_API_KEY is not set")
        data = None
        for attempt in range(4):
            with self.lock:  # polite pacing across threads
                if self.calls >= self.budget:
                    raise RuntimeError(f"request budget of {self.budget} reached")
                self.calls += 1
                wait = self.last + self.min_interval - time.time()
                if wait > 0: time.sleep(wait)
                self.last = time.time()
            hdr = {"Content-Type": "application/json", "User-Agent": f"multicity-flight-planner/{VERSION}"}
            hdr.update(self.auth_headers())
            req = urllib.request.Request(f"{self.base}/{endpoint}", data=json.dumps(body).encode(), headers=hdr, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=60) as res:
                    data = json.load(res)
                break
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode("utf-8", "replace")
                if e.code in (401, 402, 403):
                    raise SystemExit(f"Ignav refused the request (HTTP {e.code}). Check your IGNAV_API_KEY and billing. {detail}")
                if e.code in (424, 429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(2 ** attempt * 1.5); continue
                with self.lock: self.failed += 1
                raise RuntimeError(f"HTTP {e.code}: {detail}")
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 3:
                    time.sleep(2 ** attempt * 1.5); continue
                with self.lock: self.failed += 1
                raise RuntimeError(f"network error: {e}")
        with self.lock: self.ok += 1
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"_saved": time.time(), "endpoint": endpoint, "body": body, "data": data}, f)
        return data


def base_body(c):
    b = {"adults": c["adults"], "cabin_class": c["cabin"], "market": c["market"]}
    if c["children"]: b["children"] = c["children"]
    if c["max_stops"] is not None: b["max_stops"] = int(c["max_stops"])
    if c["checked_bags"]: b["checked_bags"] = c["checked_bags"]
    if c["carry_on_bags"]: b["carry_on_bags"] = c["carry_on_bags"]
    return b


# ----------------------------------------------------------------- phase 1: calendar matrix
def build_matrix(api, c, plan, log):
    matrix, currency, observed = {}, set(), {}
    def job(item):
        (a, b), (s, e) = item
        body = dict(base_body(c), origin=a, destination=b,
                    departure_date_range={"start": s.isoformat(), "end": e.isoformat()})
        return item, api.post("cheapest-dates", body)
    with ThreadPoolExecutor(api.workers) as ex:
        futs = [ex.submit(job, it) for it in plan]
        for f in futs:
            try:
                ((a, b), _), d = f.result()
            except RuntimeError as err:
                api.errors.append(str(err)); log(f"  calendar request failed: {err}"); continue
            observed[(a, b)] = d.get("observed_at")
            for row in d.get("dates", []):
                p = row.get("price")
                if row.get("status") == "priced" and p and p.get("amount") is not None:
                    matrix[(a, b, row["departure_date"])] = float(p["amount"])
                    currency.add(p.get("currency"))
    return matrix, currency, observed


# ----------------------------------------------------------------- phase 2: combine
def rank(c, matrix, top):
    o, r, k = c["origin"], c["return_to"], c["visit"]
    by_pair = {}
    for (a, b, d), p in matrix.items():
        by_pair.setdefault((a, b), {})[parse_date(d)] = p
    off = c["first_leg_overnight_days"]
    best = []
    for subset in itertools.combinations(c["candidates"], k):
        if any(m not in subset for m in c["must_include"]): continue
        for order in itertools.permutations(subset):
            stops = [o, *order, r]
            # DP over legs: state = departure date of leg i -> (cost, dates list)
            first = by_pair.get((o, order[0]), {})
            states = {d: (p, [d]) for d, p in first.items() if c["e"] <= d <= c["ld"]}
            for i in range(1, len(stops) - 1):
                city = stops[i]
                fares = by_pair.get((city, stops[i + 1]), {})
                extra = off if i == 1 else 0
                new = {}
                for d0, (cost, dates) in states.items():
                    for n in range(c["min_n"][city], c["max_n"][city] + 1):
                        d1 = d0 + dt.timedelta(days=n + extra)
                        p = fares.get(d1)
                        if p is None or d1 > c["l"]: continue
                        if c["max_trip_days"] and (d1 - dates[0]).days > int(c["max_trip_days"]): continue
                        tot = cost + p
                        if d1 not in new or tot < new[d1][0]:
                            new[d1] = (tot, dates + [d1])
                states = new
                if not states: break
            if states:
                cost, dates = min(states.values(), key=lambda t: t[0])
                legs = [(stops[i], stops[i + 1], dates[i].isoformat(), by_pair[(stops[i], stops[i + 1])][dates[i]])
                        for i in range(len(dates))]
                best.append({"order": list(order), "dates": [d.isoformat() for d in dates], "estimate": round(cost, 2), "legs": legs})
    best.sort(key=lambda x: x["estimate"])
    return best[:top]


# ----------------------------------------------------------------- phase 3: verify
def gflights(a, b, d):
    q = f"one way flights from {a} to {b} on {d}"
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(q)


def offer_summary(x):
    segs = x.get("outbound", {}).get("segments") or []
    if not segs: return None
    return {
        "price": float(x["price"]["amount"]), "currency": x["price"].get("currency"),
        "price_status": x["price"].get("status"),
        "airline": x.get("outbound", {}).get("carrier") or segs[0].get("operating_carrier_name"),
        "flights": " + ".join(f"{s.get('marketing_carrier_code','')}{s.get('flight_number','')}" for s in segs),
        "stops": len(segs) - 1,
        "depart_local": segs[0].get("departure_time_local"), "arrive_local": segs[-1].get("arrival_time_local"),
        "depart_utc": segs[0].get("departure_time_utc"), "arrive_utc": segs[-1].get("arrival_time_utc"),
        "duration_min": x.get("outbound", {}).get("duration_minutes"),
        "checked_bags_included": (x.get("bags") or {}).get("checked"),
        "self_transfer": x.get("requires_self_transfer"),
        "ignav_id": x.get("ignav_id"),
    }


def verify(api, c, cands, log):
    need = sorted({(a, b, d) for it in cands for (a, b, d, _) in it["legs"]})
    exact = {}
    def job(leg):
        a, b, d = leg
        return leg, api.post("one-way", dict(base_body(c), origin=a, destination=b, departure_date=d))
    with ThreadPoolExecutor(api.workers) as ex:
        for f in [ex.submit(job, l) for l in need]:
            try:
                leg, data = f.result()
            except RuntimeError as err:
                api.errors.append(str(err)); log(f"  exact search failed: {err}"); continue
            offers = [s for s in (offer_summary(x) for x in data.get("itineraries", [])) if s]
            offers.sort(key=lambda s: s["price"])
            exact[leg] = {"offers": offers, "observed_at": data.get("observed_at")}
    out = []
    for it in cands:
        legs, ok, notes = [], True, []
        for i, (a, b, d, est) in enumerate(it["legs"]):
            e = exact.get((a, b, d))
            if not e or not e["offers"]:
                ok = False; notes.append(f"{a}-{b} {d}: no bookable fare returned by exact search")
                legs.append({"from": a, "to": b, "date": d, "calendar_price": est, "verified": None, "link": gflights(a, b, d)})
                continue
            legs.append({"from": a, "to": b, "date": d, "calendar_price": est, "verified": e["offers"][0],
                         "observed_at": e["observed_at"], "link": gflights(a, b, d)})
        # real nights per city from arrival local date to next departure
        nights = []
        for i in range(1, len(legs)):
            prev, nxt = legs[i - 1].get("verified"), legs[i].get("verified")
            arr = parse_date((prev or {}).get("arrive_local", legs[i - 1]["date"])[:10]) if prev else parse_date(legs[i - 1]["date"])
            n = (parse_date(legs[i]["date"]) - arr).days
            nights.append(n)
            city = legs[i]["from"]
            if prev and prev.get("self_transfer"):
                notes.append(f"{legs[i - 1]['from']}-{city}: self-transfer connection (you re-check bags yourself)")
            if prev and n < c["min_n"].get(city, 0):
                notes.append(f"{city}: cheapest flight arrives {arr}, only {n} nights (min {c['min_n'][city]})")
        total = round(sum(l["verified"]["price"] for l in legs if l.get("verified")), 2) if ok else None
        out.append(dict(it, legs=legs, nights=nights, verified_total=total, complete=ok, notes=notes))
    out.sort(key=lambda x: (x["verified_total"] is None, x["verified_total"] or x["estimate"]))
    return out


def booking_links(api, it, log):
    for l in it["legs"]:
        v = l.get("verified")
        if not v or not v.get("ignav_id"): continue
        try:
            d = api.post("booking-links", {"ignav_id": v["ignav_id"]}, ttl_min=10)
        except RuntimeError as err:
            log(f"  booking links failed: {err}"); continue
        opts = []
        for o in d.get("booking_options", []):
            for k in o.get("links", []):
                opts.append({"provider": k.get("provider_name"), "type": k.get("provider_type"),
                             "price": (k.get("price") or {}).get("amount"), "url": k.get("url")})
        opts.sort(key=lambda x: (x["price"] is None, x["price"] or 0))
        l["booking_links"] = opts[:3]
        if opts:
            l["link"], l["link_label"] = opts[0]["url"], opts[0]["provider"] or "book"


# ----------------------------------------------------------------- output
def money(x, cur):
    return "n/a" if x is None else f"{cur} {x:,.2f}"


def to_markdown(c, res, cur, stamp, verified):
    lines = [f"# Multi-city fares: {c['origin']} -> pick {c['visit']} of {', '.join(c['candidates'])} -> {c['return_to']}",
             "", f"Searched {stamp}. Source: Ignav API ({'calendar + exact one-way checks' if verified else 'calendar only, not verified per flight'}). "
             f"{c['adults']} adult(s), {c['cabin']}, max {c['max_stops']} stop(s), checked bags requested: {c['checked_bags']}.", ""]
    lines += ["| # | Order | Dates | Nights | Total |", "|---|---|---|---|---|"]
    for i, it in enumerate(res, 1):
        tot = it.get("verified_total") if verified else it["estimate"]
        flag = "" if (not verified or it.get("complete")) else " (incomplete)"
        nights = it.get("nights") or [ (parse_date(it['dates'][j+1]) - parse_date(it['dates'][j])).days for j in range(len(it['dates'])-1)]
        lines.append(f"| {i} | {' > '.join([c['origin'], *it['order'], c['return_to']])} | {' / '.join(d[5:] for d in it['dates'])} | "
                     f"{', '.join(f'{x} {n}' for x, n in zip(it['order'], nights))} | {money(tot, cur)}{flag} |")
    lines.append("")
    for i, it in enumerate(res, 1):
        lines += [f"## {i}. {' > '.join([c['origin'], *it['order'], c['return_to']])}", "",
                  "| Leg | Date | Airline / flights | Stops | Dep > Arr (local) | Price | Link |", "|---|---|---|---|---|---|---|"]
        for l in it["legs"]:
            if isinstance(l, (list, tuple)):
                a, b, d, p = l
                lines.append(f"| {a}-{b} | {d} | (calendar) | | | {money(p, cur)} | [search]({gflights(a, b, d)}) |"); continue
            v = l.get("verified")
            if v:
                lines.append(f"| {l['from']}-{l['to']} | {l['date']} | {v['airline']} {v['flights']} | {v['stops']} | "
                             f"{(v['depart_local'] or '')[11:16]} > {(v['arrive_local'] or '')[5:16].replace('T',' ')} | {money(v['price'], v['currency'])} | [{l.get('link_label', 'search')}]({l['link']}) |")
            else:
                lines.append(f"| {l['from']}-{l['to']} | {l['date']} | no fare found | | | n/a | [search]({l['link']}) |")
        for n in it.get("notes", []): lines.append(f"\n- Note: {n}")
        lines.append("")
    lines += ["## Before you buy", "",
              "- These are separate tickets. If one flight is late or cancelled, the next airline owes you nothing. Leave buffer time and consider travel insurance.",
              "- Low-cost airlines charge extra for bags and seats unless you requested bags above; check at checkout.",
              "- Fares change constantly. Recheck each leg on the booking page before paying.",
              "- Calendar prices are the lowest fare per day; the exact flight can differ slightly.", ""]
    return "\n".join(lines)


def to_csv(c, res, cur):
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["rank", "order", "leg", "from", "to", "date", "airline", "flights", "stops", "depart_local", "arrive_local", "price", "currency", "total", "link"])
    for i, it in enumerate(res, 1):
        for j, l in enumerate(it["legs"], 1):
            if isinstance(l, (list, tuple)):
                a, b, d, p = l; w.writerow([i, ">".join(it["order"]), j, a, b, d, "", "", "", "", "", p, cur, it["estimate"], gflights(a, b, d)]); continue
            v = l.get("verified") or {}
            w.writerow([i, ">".join(it["order"]), j, l["from"], l["to"], l["date"], v.get("airline", ""), v.get("flights", ""), v.get("stops", ""),
                        v.get("depart_local", ""), v.get("arrive_local", ""), v.get("price", ""), v.get("currency", cur), it.get("verified_total"), l.get("link")])
    return buf.getvalue()


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Cheapest multi-city / open-jaw itineraries from separate one-way fares (Ignav API).")
    ap.add_argument("config", nargs="?", help="trip JSON file (see example-trip.json)")
    ap.add_argument("--origin"); ap.add_argument("--candidates", help="comma list of IATA codes")
    ap.add_argument("--visit", type=int); ap.add_argument("--min-nights", type=int); ap.add_argument("--max-nights", type=int)
    ap.add_argument("--earliest"); ap.add_argument("--latest"); ap.add_argument("--adults", type=int)
    ap.add_argument("--cabin"); ap.add_argument("--max-stops", type=int); ap.add_argument("--checked-bags", type=int); ap.add_argument("--market")
    ap.add_argument("--top", type=int, default=5, help="itineraries to show (default 5)")
    ap.add_argument("--verify", type=int, default=None, help="how many top itineraries to verify with exact one-way searches (default = --top, 0 = skip)")
    ap.add_argument("--links", type=int, default=3, help="fetch booking links for the top N verified itineraries (default 3, 0 = none)")
    ap.add_argument("--budget", type=int, default=300, help="maximum API attempts including retries (default 300)")
    ap.add_argument("--workers", type=int, default=4); ap.add_argument("--interval", type=float, default=0.25, help="min seconds between requests")
    ap.add_argument("--cache-dir", default="multicity-cache"); ap.add_argument("--out", default="multicity-results", help="output file prefix")
    ap.add_argument("--dry-run", action="store_true", help="show how many requests would be made, then stop")
    ap.add_argument("--offline", action="store_true", help="use cached responses only, no network")
    a = ap.parse_args()
    c = load_config(a)
    log = lambda m: print(m, file=sys.stderr)
    plan = plan_calendar(c)
    k, n = c["visit"], len(c["candidates"])
    orders = sum(1 for s in itertools.combinations(c["candidates"], k) if all(m in s for m in c["must_include"])) * __import__("math").factorial(k)
    verify_n = a.top if a.verify is None else a.verify
    max_exact = verify_n * (k + 1)
    pairs = len({p for p, _ in plan})
    print(f"Trip: {c['origin']} -> {k} of {n} cities -> {c['return_to']}, {c['e']} to {c['l']}")
    print(f"City orders to score: {orders}")
    print(f"Calendar requests (pairs x 31-day windows): {len(plan)}  [{pairs} pairs]")
    print(f"Exact one-way checks: up to {max_exact} (top {verify_n} x {k+1} legs, shared legs counted once)")
    print(f"Booking-link lookups: up to {min(a.links, verify_n) * (k+1)}")
    cap = 0 if a.offline else max(0, a.budget)
    planned = min(cap, len(plan) + max_exact + min(a.links, verify_n) * (k + 1))
    print(f"Up to {planned} requests before retries (~US$ {planned*0.002:.2f} at the first paid rate). "
          f"Attempt limit including retries: {cap}")
    if a.dry_run:
        return
    key = os.environ.get("IGNAV_API_KEY", "").strip()
    if not key and not a.offline:
        sys.exit("IGNAV_API_KEY is not set. Get a free key at https://ignav.com/signup, then: export IGNAV_API_KEY=your_key")
    api = Ignav(key, a.cache_dir, a.workers, a.interval, a.budget, a.offline)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    log(f"[1/3] Calendar matrix: {len(plan)} requests...")
    matrix, curs, observed = build_matrix(api, c, plan, log)
    if not matrix:
        sys.exit("No fares returned. Nothing was ranked and no prices were invented. Errors: " + "; ".join(api.errors[:5] or ["empty responses"]))
    cur = sorted(x for x in curs if x)[0] if curs else "?"
    if len(curs) > 1: log(f"  warning: mixed currencies {curs}")
    log(f"  {len(matrix)} priced (pair, date) cells")
    log("[2/3] Scoring orders and dates...")
    cands = rank(c, matrix, max(a.top, verify_n))
    if not cands:
        sys.exit("No itinerary fits the dates and nights with the fares found. Widen the window, lower min nights, or add cities.")
    verified = verify_n > 0
    if verified:
        log(f"[3/3] Verifying top {verify_n} with exact one-way searches...")
        res = verify(api, c, cands[:verify_n], log)
        if a.links:
            for it in [x for x in res if x["complete"]][:a.links]:
                booking_links(api, it, log)
    else:
        res = cands
    res = res[:a.top]
    md = to_markdown(c, res, cur, stamp, verified)
    out = {"searched_at": stamp, "currency": cur, "trip": {k2: v for k2, v in c.items() if k2 not in ("e", "l", "ld")},
           "api": {"paid_requests": api.ok, "attempted": api.calls, "cache_hits": api.cached, "failed": api.failed, "errors": api.errors[:20]},
           "matrix_cells": len(matrix), "results": res}
    with open(a.out + ".md", "w", encoding="utf-8") as f: f.write(md)
    with open(a.out + ".json", "w", encoding="utf-8") as f: json.dump(out, f, indent=2, default=str)
    with open(a.out + ".csv", "w", encoding="utf-8", newline="") as f: f.write(to_csv(c, res, cur))
    print(md)
    print(f"API: {api.ok} successful requests, {api.cached} from cache, {api.failed} failed. Files: {a.out}.md / .json / .csv")


if __name__ == "__main__":
    main()
