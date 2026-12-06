# Internship Radar

A self-updating database of **undergrad internships** in legal, compliance, privacy, private wealth,
consulting and banking, at big law firms, large banks, startups and everything in between.
Runs free on GitHub Actions, stores everything in SQLite, and pushes alerts to your phone.

## What it's set up to find (`config.yaml`)

| Search | What it matches | Employers |
|---|---|---|
| `legal` | legal, law, paralegal, contracts, compliance, privacy, regulatory, ethics, litigation, IP, GDPR, AML/KYC… | **any employer** (banks, startups, corporations) |
| `biglaw` | the above plus recruiting, attorney development, practice support, knowledge management, docketing… | Am Law 10 only |
| `banks` | **any** internship / summer analyst role except pure engineering | ~30 large banks |
| `wealth` | wealth, private wealth, private banking/client, family office, asset management, financial planning | any employer |
| `consulting` | consulting, consultant, strategy, advisory, business analyst | any employer |

Each search is split into **`--ideal`** (priority 4 push: NYC, Chicago, Boston, Bay Area, LA, **Washington DC**) and
**`--ok`** (priority 3: Austin, Dallas). `watch-legal-any-location` silently archives legal roles in every other city.

Eligibility filtering (all searches): only internships / co-ops / fellowships / summer analyst programs are stored; postings that
say J.D./law student/2L/3L/LL.M./bar admission, "class of 2026/2027", "recent graduate" or "summer 2026" are skipped;
"Summer Associate" programs are skipped. Target cycle: Summer 2027 (you graduate May 2028).

## Setup (about 10 minutes)

1. Install the **ntfy** app ([ntfy.sh](https://ntfy.sh)) and subscribe to a long random topic.
2. Create a GitHub repo (public = unlimited free Actions minutes) and push this folder.
3. Repo → *Settings → Secrets and variables → Actions* → add `NTFY_TOPIC`.
4. **Strongly recommended:** free key from [developer.adzuna.com](https://developer.adzuna.com) → secrets `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`.
   Adzuna is the main route to banks, non-Am-Law-10 employers and startups.
5. *Actions* → enable workflows → **Run workflow** once (seeds the DB silently, no alert flood).

## Using the database

The workflow publishes `listings.db` and `open_listings.csv` to an orphan `data` branch (one force-pushed commit, so history never bloats).

```bash
git fetch origin data && mkdir -p data && git show FETCH_HEAD:listings.db > data/listings.db
pip install -r requirements.txt
python -m tracker stats
python -m tracker list --since 24h
python -m tracker list --search wealth--ideal
python -m tracker list --search banks--ideal --text "wealth"
python -m tracker show icims:careers-lw.icims.com:8437
```

## Where listings come from

| Source | Status |
|---|---|
| Latham, Sidley, Ropes & Gray | iCIMS portals (confirmed from live job URLs); full description + location per posting |
| Kirkland & Ellis | Talemetry staff-jobs site (confirmed), read as HTML |
| Skadden, Gibson Dunn, DLA Piper, Simpson Thacher, Baker McKenzie, White & Case | **platform not verified**; only found if the Adzuna aggregator indexes them |
| Banks (JPMorgan, Goldman, Morgan Stanley, BofA, Citi, Wells Fargo, UBS…) | via Adzuna only. Most run custom career sites with no public feed |
| Startups | direct from Greenhouse/Ashby/Lever boards: Stripe, Coinbase, Robinhood, Figma, Databricks, Brex, Ramp, Notion, OpenAI, Plaid (**slugs unverified**; a wrong one logs a warning) + anything Adzuna finds |
| Workday-based employers | supported (`type: workday`), none pre-configured: each needs its tenant/site from its careers URL |

## Honest limitations

- **Untested against live sites.** Built without internet access. The logic is covered by 53 tests and a simulated
  end-to-end run, but the first real run may need tweaks. Check the Actions log for `WARNING` lines per source.
- **Not instant.** GitHub cron is best-effort (often 5-15 min late). Adzuna is polled every 3 hours, so banks and most
  non-direct employers lag; direct sources (iCIMS/Talemetry/startup boards) are checked every ~10 minutes.
- **Adzuna quota:** 24 queries every 3 hours is ~190 API calls/day. Lower `queries` or raise `min_interval_minutes`
  if your plan allows less.
- **Consulting/wealth are not employer-restricted** so they can be chatty. Narrow with `companies:` in that search if so.
  Alerts are capped at 8 individual pushes per run, with the rest as one summary.
- **Banks "any role" excludes pure-engineering titles** (software, developer, data engineer…). Edit `skip_titles` to change.
- **No LinkedIn/Indeed/Handshake** (they block automated access and prohibit scraping).
- Company matching is fuzzy; `"UBS*"` style entries opt in to prefix matching. Rare false positives can be silenced with `exclude_companies`.
- GitHub disables scheduled workflows after 60 days without repo activity; click *Run workflow* if alerts stop.

## Customising

Edit `config.yaml`, commit; the workflow re-runs and re-applies your searches to everything stored (silently).
Keyword lists live under `defs:`. Keywords are whole words, case-insensitive; `*` = prefix; phrases work.
Optional: `company_lists: {sp500: {source: wikipedia_sp500}}` + `companies_in: [sp500]` restricts a search to the S&P 500.

Tests: `python -m unittest discover -s tests -v`
