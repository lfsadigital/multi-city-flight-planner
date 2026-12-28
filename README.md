# Multi-City Flight Planner

Find the cheapest way to visit **3-4 of your 6-7 favourite cities** on one trip, flying separate one-way tickets from home and back.

Example: from Rio (GIG), choose 4 of Lisbon, Madrid, Barcelona, Rome, Paris, Amsterdam and Budapest, at least 3 nights each, leaving between 1 and 12 March. The planner finds which cities, in which order, on which dates cost the least, for example GIG > LIS > MAD > FCO > GIG.

How it works: each leg (city pair x date) is priced once into a price matrix. A script then tests every combination of cities, orders and dates against that matrix (840 city orders for "4 of 7") and re-checks the winners flight by flight. It never searches whole itineraries one by one, which is why it stays cheap and fast.

It is a skill: a set of instructions (`SKILL.md`) plus a small Python script (`multicity.py`) that an AI agent follows. It works with Grok Bot, Claude Code, Codex, ChatGPT and similar agents.

## Two modes

| | Ignav mode | AI-only mode |
|---|---|---|
| Who | Comfortable pasting one command in a terminal (or your agent can run code) | Anyone |
| Prices | Real fares from the Ignav flight API, with airline, flight numbers, times and booking links | Approximate, read by the AI from Google Flights, Skyscanner, Kayak or airline sites |
| Size | Full search: 7 candidates, 4 visits, a month-wide window | About 4 candidates and 2-3 dates per leg |
| Cost | Free for the first 1,000 Ignav requests (a 4-of-7 search uses about 60-100), then US$2 per 1,000 at the first paid tier | Free (uses your AI plan) |

In both modes no price is ever invented. If a search fails, the result says so.

## Get an Ignav API key (about 2 minutes, no card needed to start)

1. Go to https://ignav.com/signup and sign up with your email.
2. Open the verification email and click the link.
3. Copy your API key from https://ignav.com/dashboard.
4. Make it available to the script without pasting it into chat:
   - macOS / Linux: `export IGNAV_API_KEY=your_key_here`
   - Windows PowerShell: `$env:IGNAV_API_KEY="your_key_here"`

Pricing (checked 28 Dec 2026, https://ignav.com/pricing): 1,000 free requests once (they do not reset monthly), then US$2 per 1,000 successful requests at the first paid tier, billed monthly. Failed requests are not billed. No per-account rate limit (https://ignav.com/docs/faq). One "cheapest dates" request covers up to 31 departure dates. Terms: https://ignav.com/terms. Keep your key private; you are responsible for usage on it.

## Run it yourself (Python 3.8+, nothing to install)

```bash
python3 multicity.py example-trip.json --dry-run     # shows how many API requests it will use
python3 multicity.py example-trip.json --top 5       # real search
```

Or without a file:

```bash
python3 multicity.py --origin GIG --candidates LIS,MAD,FCO,CDG,AMS --visit 3 \
  --min-nights 3 --max-nights 5 --earliest 2027-03-01 --latest 2027-03-25 --market BR
```

Results are printed as a table and saved to `multicity-results.md`, `.json` and `.csv`. The planner reuses searches for 30 minutes and booking links for 10 minutes in `multicity-cache/`. Use `--offline` to guarantee a run sends no requests.

Useful options: `--top N` itineraries to show, `--verify N` how many to re-check flight by flight (0 = calendar only), `--links N` booking links for the top N, `--budget N` hard cap on API attempts including retries (default 300), `--offline` reuse cached answers only.

Edit `example-trip.json` for your trip. `min_nights` can be one number or per city (`{"default": 3, "FCO": 4}`). Set `first_leg_overnight_days` to 1 when the first flight lands the next day (e.g. Brazil to Europe).

## Install as a skill

- **Grok Bot:** ask your bot to "save this as a skill" and paste the contents of `SKILL.md`. Upload `multicity.py` and `example-trip.json` to your bot's computer for Ignav mode. Without them it uses AI-only mode.
- **Quick install with git (Claude Code):** `git clone https://github.com/lfsadigital/multi-city-flight-planner.git ~/.claude/skills/multi-city-flight-planner`
- **Quick install with git (Codex):** `git clone https://github.com/lfsadigital/multi-city-flight-planner.git ~/.agents/skills/multi-city-flight-planner`
- **Claude Code:** copy this folder to `~/.claude/skills/multi-city-flight-planner/` (all projects) or `.claude/skills/multi-city-flight-planner/` inside a project.
- **Codex (CLI / IDE / ChatGPT desktop):** copy this folder to `~/.agents/skills/multi-city-flight-planner/` (all projects) or `.agents/skills/` in a repository.
- **ChatGPT or any other chat AI:** paste `SKILL.md` into the chat or into a custom GPT / project instructions. Without code execution it will use AI-only mode.

Then ask: "Plan a trip from Rio to 4 of these 7 European cities in March, 3 nights minimum each."

## Limits (please read)

- **Separate tickets have no protection.** If one flight is delayed or cancelled, the next airline does not have to rebook you. Leave a night between legs and consider insurance.
- **Bags cost extra** on low-cost airlines (Wizz Air, Ryanair, easyJet, Vueling); many basic fares do not even include an overhead-bin bag. Request bags in the trip settings or add the fees yourself.
- **Prices change all the time.** Results are a snapshot with a timestamp. Recheck every leg before paying, and buy the long-haul legs first.
- The search covers what Ignav (or the websites, in AI-only mode) returns. Some airlines or fares may be missing.
- The tool does not book or pay. You buy each ticket yourself.
- Similar commercial tools exist (for example Kiwi.com "Nomad"); this one is free, open and runs with your own key.

## Files

- `SKILL.md` - instructions for the AI agent
- `multicity.py` - the search script (Python standard library only)
- `example-trip.json` - Rio + 7 European candidates, visit 4
- `media/` - cover, icon and explainer slides

Made by LFSA Digital. Free to use (MIT license). Tips welcome.
