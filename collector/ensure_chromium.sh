#!/usr/bin/env bash
# Reuse the pinned, cached browser. Install apt dependencies only if the real
# headless launch fails; verify the browser before any production requests.
set -euo pipefail
python -m pip install 'playwright==1.55.0'
python -m playwright install chromium
smoke() {
  python - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch()
    try:
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_content("<p id='ready'>ready</p>")
        assert page.locator("#ready").inner_text() == "ready"
    finally:
        browser.close()
print("Chromium launch and local render passed")
PY
}
if smoke; then
  echo "Cached Chromium dependencies ready; apt installation skipped"
else
  echo "Chromium launch failed; installing required dependencies once"
  python -m playwright install-deps chromium
  smoke
fi
