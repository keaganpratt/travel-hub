# Travel hub

Personal watcher that **only notifies, never books**:

- **Restaurants:** checks every 2 minutes and pushes to your phone when a table opens at a restaurant on your list, for the dates (or any day), time window and party size you want. It also sends a heads-up shortly before new reservations are released. Supports Resy, SevenRooms, OpenTable (experimental) and restaurants' own booking pages.
- **Flights:** once a day, checks the routes you've flagged. Alerts when a price crosses your target or moves by a set percentage (15% by default). Weekly, it also suggests cheaper alternatives: ±1 day, two one-way tickets, or a different airport.
- **Deals:** once a day, scans points and travel blogs (and optionally newsletters in the hub's own inbox) for award sales, points discounts and fare sales that mention your airlines or routes.

## How it's laid out: two repos

| Repo | Visibility | Holds |
|---|---|---|
| `travel-hub` (this one) | **Public** | Code, workflows, the editor page, example configs in `examples/` |
| `travel-hub-private` | **Private** | Your watchlist, flight routes, deal settings, alert history, price history, `STATUS.md` |

The code repo is public because public repos get unlimited free GitHub Actions minutes, which is what makes 2-minute checks free. Your personal data never goes in it:

- The workflows check out the private repo using a token stored as a secret.
- Run logs print nothing about your restaurants, dates, routes or deals.
- History is saved back to the private repo only.

## One-time setup (~25 min)

1. **Create two GitHub repos:** `travel-hub` (**Public**) and `travel-hub-private` (**Private**). Leave "Add a README" unticked on both.
2. **Push both folders:**
   ```
   cd ~/travel-hub          && git add -A && git commit -m "Initial travel hub" && git remote add origin https://github.com/<you>/travel-hub.git && git push -u origin main
   cd ~/travel-hub-private  && git add -A && git commit -m "Initial data"       && git remote add origin https://github.com/<you>/travel-hub-private.git && git push -u origin main
   ```
3. **Token for the private repo:** GitHub → Settings → Developer settings → **Fine-grained tokens** → Generate. Set *Repository access* to **only `travel-hub-private`**, and *Permissions* to **Contents: Read and write**. The workflows and the editor both use this token.
4. **Phone alerts (ntfy):** install the **ntfy** app and subscribe to a random topic name, e.g. `travel-alerts-7f3k9q2`. Anyone who knows the name can read the alerts.
5. **Resy credentials:** log in at resy.com in Chrome and open DevTools (F12) → **Network**. Click any restaurant, then click a request to `api.resy.com`. Under *Request Headers*, copy:
   - the text inside the quotes of `authorization: ResyAPI api_key="…"` → `RESY_API_KEY`
   - the value of `x-resy-auth-token` → `RESY_AUTH_TOKEN`

   The token expires from time to time. When it does, you'll get a "Watcher failing" push; repeat this step.
6. **Flight data (SerpApi, optional until you add routes):** sign up at serpapi.com (free: 100 searches a month) and copy the key.
7. **Add secrets to the public `travel-hub` repo:** Settings → Secrets and variables → Actions → New repository secret.
   `PRIVATE_REPO_TOKEN`, `NTFY_TOPIC`, `RESY_API_KEY`, `RESY_AUTH_TOKEN`, and optionally `SERPAPI_KEY`, `INBOX_USER`, `INBOX_PASSWORD`.
   If the private repo isn't named `<you>/travel-hub-private`, also add a **variable** `PRIVATE_REPO` with its full name.
8. **Lock down the public repo:** Settings → Actions → General → "Fork pull request workflows from outside collaborators" → **Require approval for all outside collaborators**.
9. **Test:** Actions → *Restaurant watcher* → Run workflow. Set *minutes* to `0` for a single check and untick *public logs* to see details. **Delete that run afterwards**, because its log is public. Then let the schedule take over.

## Day-to-day

### Restaurant editor (no YAML needed)

Open [`editor/index.html`](editor/index.html) in your browser. Add or remove restaurants, and change dates (single days or ranges), times, party size, weekdays and release times. Press **Save**. It writes to `config/restaurants.yaml` in your **private** repo, and the watcher picks the change up within a couple of minutes.

- **First time:** click *Settings*. Enter `you/travel-hub-private` and the fine-grained token from setup step 3. The token stays in your browser.
- **Paste a booking link:** the editor detects Resy, OpenTable or SevenRooms.
- **On your phone:** the editor has no secrets in it, so it can be hosted for free. Two options are Cloudflare Pages (build output folder `editor`) or Netlify Drop (drag the `editor` folder onto app.netlify.com/drop). Then add it to your home screen.

### Flights and deals

Edit `config/flights.yaml` and `config/deals.yaml` in the **private** repo, on github.com or in the GitHub mobile app. Each file explains its fields. `examples/` in this repo has the same files with comments, for reference.

**Finding a restaurant's booking URL:**
- Resy: `resy.com/cities/<city>/venues/<name>`
- OpenTable: `opentable.com/r/<name>`
- SevenRooms: `sevenrooms.com/reservations/<name>`

Many "book on our website" restaurants embed SevenRooms or Resy, so click *Reserve* on their site and see where it goes. If it's none of those, use platform `page`.

## How often things run

- **Restaurants: every 2 minutes**, set by `check_every_minutes` in the watchlist defaults. OpenTable and page watchers default to every 10 minutes. GitHub can't schedule anything more often than every 5 minutes, so each run stays alive for about 55 minutes and checks inside that run. A new run is queued every 30 minutes and starts when the previous one ends. Expect a gap of a minute or two between runs, and longer if GitHub is busy.
- **Easy on Resy:** each check makes one calendar request per restaurant. A day's time slots are re-fetched only when that day's status changes (newly released, a cancellation) or every 15 minutes otherwise.
- **Release reminders:** a high-priority push about 30 minutes before your dates go live (`remind_minutes`). On Resy the watcher also records when new days appear. After a few days it tells you if the configured release time looks wrong, and it learns the time for restaurants you haven't configured.
- **Flights and deals:** daily at 7am Central (8am in summer).

## Newsletter inbox (optional)

1. Create a new Gmail account just for this. Turn on 2-step verification and create an **app password**.
2. Subscribe that address to newsletters such as Thrifty Traveler, Going, and The Points Guy daily.
3. In your personal email, auto-forward airline marketing emails (e.g. from `united.com`) to it. Member-only promos go only to the email on your airline account.
4. Add the secrets `INBOX_USER` and `INBOX_PASSWORD`.

The daily job reads new mail without marking it read. Matches appear in the deals push and in `STATUS.md`.

## Limits to know about

- **Resy and OpenTable** have no official APIs. This reads the same availability data their websites show and never books. It can break when they change their sites, and it's outside their terms of service. Checking every 2 minutes on your own Resy login is more noticeable than occasional checks. If you get rate-limit errors or a warning from Resy, raise `check_every_minutes`.
- **GitHub's terms:** keeping a workflow running around the clock is a grey area under GitHub's Actions terms. It's common for small personal projects, but GitHub could throttle or disable it. Raising `check_every_minutes` or shortening the runs reduces the load.
- **OpenTable is experimental.** It's loaded in a headless browser, which may still be blocked. OpenTable's own "Notify me" is a good backup.
- **Points prices:** the free tier has no live award-seat data. Set `award_points` on a route to see cents-per-point vs. cash. The deals feed catches promos like discounted award sales.

## Running locally (optional)

```
pip install -r requirements.txt
set HUB_CONFIG_DIR=..\travel-hub-private\config
set HUB_STATE_DIR=..\travel-hub-private\state
set HUB_DATA_DIR=..\travel-hub-private\data
set HUB_STATUS_PATH=..\travel-hub-private\STATUS.md
set DRY_RUN=1
python -m hub.check_restaurants
python -m hub.check_flights
python -m hub.check_deals
python -m hub.status
```
