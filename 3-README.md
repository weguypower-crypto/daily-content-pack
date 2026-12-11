# Daily trending content pack

Every morning this builds one page of ready-to-post drafts for four things: ornamental
plants, apps and website service, hiring posts, and CYRAVO. It also scans the collab
sources for open brand collaborations and flags anything that changed.

Nothing is posted anywhere. The page is a draft. He answers with a number and the post
gets written or scheduled by hand.

## Where the pack appears

After each run the page is committed to `docs/` and published by GitHub Pages:

- today: `https://weguypower-crypto.github.io/daily-content-pack/`
- archive: `pack-YYYY-MM-DD.html` in the same folder
- machine-readable copy: `docs/latest.json`
- one-line summary for the morning report: `docs/summary.txt`
- hook cards: `docs/cards/plants.png`, `apps.png`, `hiring.png`, `cyravo.png`

The run starts at 05:45 IST every day, and can also be started by hand from the
Actions tab (`Run workflow`).

## What it produces each day

For each of the four niches:

1. Three hook options, with the pick marked (short, one idea, a number where possible).
2. A listing or post title.
3. Copy for Facebook, Instagram, X, Telegram and a WhatsApp status line, each within
   that platform's character limit and with its own hashtag set.
4. A hook card PNG, 1080x1350, red and yellow, outlined text, WhatsApp number in the
   bottom bar, Like / Share / Comment / Follow row.
5. A four-shot reel script with timings and on-screen text.
6. The trend source it used, with the link, so the angle can be checked.

On Malayalam and Hindi days (rotating English, Hindi, Malayalam) the plant section also
carries a translated price-list block, matching the language rotation he set for
Facebook listings.

The collab section lists each source, whether it was readable, and whether its content
changed since yesterday, plus the collab news headlines of the last 12 days. The filter
drops anything that states a follower minimum, a joining fee, or a buy-first
reimbursement.

## Where the data comes from

Free, no API key, no account:

- Google Trends India (daily trending searches RSS)
- Google News RSS, one query set per niche
- Hacker News front page (for the app and CYRAVO angles)
- the collab pages listed in `config.json`

Google News RSS is the main trend feed. Google Trends India is mostly general news, so
it only feeds a post when a headline matches one of his niche keywords.

## What is still his hand

- Choosing the post (answer with the number).
- Adding the photo or shooting the reel. The cards are text only; a plant post still
  needs his own plant photo.
- Picking music from Instagram or Facebook's licensed library at upload.
- Opening a collab form to confirm eligibility. The forms sit behind a login or on
  Google Forms, so the pack can only flag candidates.

## Editing it

Everything he might want to change lives in `config.json`: prices, roles, hashtags,
news queries, platform limits, posting slots, collab sources, the WhatsApp number.
The Python file holds the templates and the scoring.

## Free route, and what is not free

This runs on GitHub Actions on a public repository: free, no card, no server, no trial
that expires. Public repositories get unlimited Actions minutes, and GitHub Pages is
free for public repositories.

Not free, and therefore not used: n8n Cloud, Postiz Cloud, Meta's WhatsApp Business API,
any LLM API key. The copy is template-based, not model-generated. If he later wants
model-written copy, a free-tier Gemini key could be added as a repository secret, but
that is a separate decision and it still costs nothing today only while the free tier
lasts.

The Oracle free VM is not needed for this. If it ever comes up, it would add one thing
only: running the same script with ffmpeg to render actual videos instead of shot
scripts.
