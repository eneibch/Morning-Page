# My morning page

A daily page with weather, teams, key dates, news, markets and a short read.

## Put it online
1. Create a free GitHub account and a new **public** repository.
2. Upload everything in this folder, including the hidden `.github` folder.
3. In the repository, open **Settings > Pages** and set **Source** to **GitHub Actions**.
4. Open **Actions > Daily refresh > Run workflow**. Your page address appears when it finishes.

## Turn on the AI-written daily read (optional)
Add a Claude API key under **Settings > Secrets and variables > Actions** with the name
`ANTHROPIC_API_KEY`. Without it, the page shows a Wikipedia introduction on the day's topic.
Never put the key in any file here, because the repository is public.

## Turn on posts from X (optional, paid)
Create an X developer account, buy credits, set a spending limit, and add the bearer token the same
way with the name `X_BEARER_TOKEN`. The page reads up to 48 posts a day from the independent accounts
under `voices` in `config.json` and shows the three per group that drew the most discussion.
Without a token, the card lists the accounts as links.

## How headlines are chosen
Each list starts in feed order. Outlets under `prefer` move up, stories naming your teams move up
further, and anything containing a word under `skip` or `exclude` is dropped. A league list shows at
most two stories about your team, so the rest stays league-wide.

## Wall Street Journal
The page uses WSJ's headline feeds, so it needs no login. Links open wsj.com, where you read full
articles with your own subscription. Never put your WSJ password in these files.

## Change what it shows
Use **Customize** on the page to move, resize or hide cards (saved in that browser).
Edit `config.json`: teams, outlets, skipped words, X accounts, key dates, alerts and reading topics.
Key dates are a hand-kept list, so update them when leagues announce changes.

If a source fails, that section keeps its earlier data and the page footer says so.
