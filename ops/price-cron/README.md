# Independent price workflow watchdog

This deployable Cloudflare Worker only checks GitHub Actions and requests the existing price-tick workflow on main when it is overdue. It does not fetch merchant pages, bypass source limits, modify the Pages site, or expose an HTTP trigger. The existing workflow retains source holds, per-source spacing, validation, and publication controls.

- Free Worker account only; verify the plan before provisioning.
- Use the accompanying Wrangler configuration (five-minute UTC cron, no public routes or preview URLs).
- GitHub fine-grained PAT restricted to LHmagic-dot/ai-price-aggregator; repository Actions read/write only, automatic Metadata read. Put it in the Worker encrypted secret GITHUB_ACTIONS_TOKEN. Do not commit or paste it into chat.
- Run node --test worker.test.mjs for local mock tests.
- Verify Cloudflare cron logs and GitHub workflow_dispatch run times. A five-minute trigger is not a guaranteed completed scrape of every product in five minutes; GitHub can still queue runs.
- To stop, remove the Worker cron and revoke the dedicated PAT. Existing Pages and GitHub cron remain independent.

Deployment status is separate from this source commit; do not infer it from the presence of this folder.
