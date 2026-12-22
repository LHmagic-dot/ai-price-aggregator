# AI Price Aggregator

Official personal subscription prices for ChatGPT, Claude, Gemini, and Grok across 10 countries, with CNY comparison.

- Static site output: `public/`
- Cloudflare Pages framework preset: None
- Build command: leave empty
- Build output directory: `public`
- GitHub Actions refreshes `public/data/status.json` hourly and can also be run manually from the Actions tab.
- The page fetches the latest available price and FX data when opened and every 30 minutes while open. This is near-real-time, not second-by-second; source collection dates are shown on the page.

Scope: official subscription prices only. No finished accounts, recharge services, shared accounts, SMS-code services, or contact/lead-generation content.
