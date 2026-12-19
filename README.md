# Most-followed tennis players

A static page (`index.html`) that ranks players by followers on Instagram, X and TikTok. Open it directly in a browser; no server is needed.

## Monthly update

Counts come from [Bright Data](https://brightdata.com), a third-party service that reads public profiles. It is not an official API of any of the platforms.

1. Create an account there and make an API key under Account settings.
2. Set it as the `BRIGHTDATA_API_KEY` environment variable. Never put it in a file here.
3. Run `python update.py`. It can take several minutes.

`python update.py --dry-run` lists the accounts without fetching anything.

An update uses about one record per account (192 at the moment). The free tier is 5,000 a month. Bright Data does not stop at the limit: if you have used it up, for example with their other products, further use is charged to your account balance. `update.py` refuses to look up more than 1,000 accounts in one run.

If an account fails, or its count moves more than 40% in a month, the previous count is kept and a message is printed.

## Put it online and automate it (GitHub)

1. Create a public GitHub repository, ticking the option to add a README.
2. Settings > Pages: set Source to "GitHub Actions".
3. Settings > Secrets and variables > Actions: add the repository secret `BRIGHTDATA_API_KEY`.
4. Add file > Upload files: drag in everything here, including the `.github` folder, and commit to `main`. This publishes the site.
5. Actions > "Monthly update and publish" > Run workflow fetches new counts straight away. After that it runs on the 1st of each month.

The site address is `https://YOUR-USERNAME.github.io/REPOSITORY-NAME/`.
## Files

- `players.json`: who is tracked, and their account names. Add or fix players here, with their birth date (`born`), which drives the age filter. Set `active` to `false` when someone retires; this is not updated automatically.
- `data/history.csv`: every count, with its date and source. You can add rows by hand, then run `python update.py --build`.
- `data/data.js`: generated from the two files above. Don't edit it.

Handles come from Wikidata, with some TikTok names from news articles.
