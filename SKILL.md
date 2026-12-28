---
name: multi-city-flight-planner
description: Find the cheapest multi-city / open-jaw trip built from separate one-way tickets. Use when someone has a fixed home airport, a list of candidate cities (e.g. 5-7), wants to visit only some of them (e.g. 3-4) with minimum nights in each, inside a flexible date window, and wants the cheapest order and dates. Not for simple round trips or booking/paying.
---

# Multi-city flight planner

Goal: from a fixed origin and final return, pick K of N candidate cities, choose the order and the dates, and rank the cheapest itineraries made of separate one-way tickets (e.g. GIG > FCO > BUD > AMS > CDG > GIG).

Method, always: price each leg once (city pair x date) into a price matrix, then combine subsets, orders and dates from the matrix. Never search whole itineraries one by one.

Two modes:
- **Ignav mode** (real prices, full search): the user has an Ignav API key and can run `python3`. The script `multicity.py` (in this skill's folder) does everything.
- **AI-only mode** (no key, no script): you search the web yourself. Limited to about 4 candidate cities and a few dates. Every price is approximate and must show its source and the time you checked it.

Never invent, estimate or "fill in" a price. If a source or the API fails, say so and leave the cell empty.

## 1. Questionnaire (ask in one message, accept short answers)

1. Home airport for departure and final return (IATA code or city). Same airport for return?
2. Candidate cities (up to 7). Any must-visit city?
3. How many of them to visit (e.g. 3 or 4)?
4. Minimum nights per city (one number, or per city). Maximum nights per city?
5. Date window: earliest departure, latest departure from home, latest return home. Max total trip length?
6. Passengers (adults, children), cabin, max stops per leg (0/1/2), checked bags, carry-on needed?
7. Currency / market (e.g. BR for BRL, US for USD).
8. Do you have an Ignav API key and can you run a terminal command? (If unsure: no.)
9. Quick search (top 3, fewer checks) or detailed (top 5-10, more dates)?

Use sensible defaults if they skip something: 1 adult, economy, max 1 stop, no checked bag, 3 nights min, 6 max, market of the home country. Repeat the final parameters back in one short line before searching.

## 2. Pick the mode

- Key available AND you (the agent) can run shell commands, or the user can: **Ignav mode**.
- Otherwise: **AI-only mode**. If the user wants more than ~4 cities or a wide window, tell them AI-only will be partial and that Ignav mode (free key, 1,000 free requests) gives the full search.

## 3. Ignav mode

1. Write the trip to `trip.json` (format below; see `example-trip.json`).
2. The key must come from the environment: `export IGNAV_API_KEY=...` (macOS/Linux) or `$env:IGNAV_API_KEY="..."` (PowerShell). Never print, echo, log or save the key. If the user pastes it in chat, tell them to rotate it later at https://ignav.com/dashboard.
3. Show the cost first: `python3 multicity.py trip.json --dry-run`. Show the planned requests and the cap including retries. Each account gets 1,000 free requests once. The first paid tier costs US$2 per 1,000 successful requests.
4. Run: `python3 multicity.py trip.json --top 5` (quick: `--top 3 --links 1`; detailed: `--top 10 --verify 10`).
5. Show the markdown table it prints (also saved as `multicity-results.md/.json/.csv`). Keep the timestamp and the "Before you buy" notes.
6. If it exits with an error (bad key, no fares, network), report the error text. Do not substitute guessed prices. Offer AI-only mode as a fallback, clearly labelled.

What the script does: (1) one Ignav `cheapest-dates` call per city pair covers 31 days of lowest one-way fares; (2) a dynamic program scores every subset x order x date combination that respects min/max nights and the window; (3) the top itineraries are re-checked leg by leg with Ignav `one-way` searches (real airline, flight numbers, times, price) and re-ranked, with real nights computed from arrival dates (overnight flights included); (4) booking links for the top results. The planner caches searches for 30 minutes and booking links for 10 minutes in `multicity-cache/`. Use `--offline` to avoid all new requests.

trip.json fields: `origin`, `return_to` (optional, defaults to origin), `candidates` [IATA], `must_include` [], `visit`, `min_nights` (number or {"default":3,"FCO":4}), `max_nights`, `earliest_departure`, `latest_departure` (optional), `latest_return`, `max_trip_days` (optional), `first_leg_overnight_days` (1 for overnight long-haul first leg, else 0), `adults`, `children`, `cabin`, `max_stops`, `checked_bags`, `carry_on_bags`, `market`.

## 4. AI-only mode

Keep it small: at most 4 candidate cities, visit 3, and 2-3 departure dates per leg.

1. List the legs you need: home > each city, each city > each other city, each city > home. With 4 cities that is 4 + 12 + 4 = 20 pairs. Fix rough dates per leg from the window and min nights (first leg day D, next leg D + nights + 1 if the first flight is overnight).
2. Price each pair on its 2-3 dates, cheapest first: Google Flights (`https://www.google.com/travel/flights?q=one%20way%20flights%20from%20GIG%20to%20LIS%20on%202027-03-01&curr=BRL&hl=en`), then Skyscanner, Kayak or the airline's own site. If your fetch tool gets an "upgrade your browser" or captcha page, try a shell `curl` with a desktop browser User-Agent, or a real browser, or the next site. Use the date grid / price graph to see neighbouring days.
3. Record each cell as: pair, date, price + currency, airline, stops, source site, time checked. Missing = empty, not guessed.
4. Combine by hand or in a small table: for every order of the chosen cities, add the legs on dates that respect min nights; keep the 3 cheapest.
5. Label the result "Approximate prices from web search, checked <time, timezone>. Not a full search."

## 5. Output format

Header line: route, search time (with timezone), source (Ignav or which websites), passengers, cabin, bags.

Ranked table:

| # | Order | Leg dates | Nights per city | Total |
|---|---|---|---|---|

Then, per itinerary, one row per leg: from-to, date, airline + flight numbers, stops, departure > arrival local time, price, booking or search link.

Close with the guardrails below, every time.

## 6. Guardrails (state them in every result)

- **Separate tickets:** if one flight is late or cancelled, the next airline owes nothing. Leave buffer time between legs (ideally a night, never a same-day connection between separate tickets) and consider travel insurance.
- **Bags:** low-cost fares (Wizz, Ryanair, easyJet, Vueling...) usually exclude checked and even overhead-bin bags. Add bag fees before comparing.
- **Prices change:** results are a snapshot. Recheck every leg on the booking page before paying, and buy the long-haul legs first.
- **Self-transfer** connections inside one leg mean collecting and re-checking bags yourself.
- You do not book, pay or enter personal data. The user buys each ticket themselves.
