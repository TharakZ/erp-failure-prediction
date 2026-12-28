"""Takes screenshots of every dashboard view (for checking the UI and for the dissertation).

    python tests/screenshot_dashboard.py --url http://localhost:8000/dashboard/ --out docs/screenshots
"""
import argparse
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

VIEWS = ["overview", "timeline", "forecasts", "incidents", "model"]


async def main(url, out, width, dark):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": width, "height": 900},
                                      color_scheme="dark" if dark else "light")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        await page.goto(url)
        await page.wait_for_timeout(2500)
        for v in VIEWS:
            await page.click(f'#tabs button[data-view="{v}"]')
            await page.wait_for_timeout(1800)
            suffix = "-dark" if dark else ""
            await page.screenshot(path=str(out / f"{v}{suffix}.png"), full_page=True)
        await browser.close()
        if errors:
            print("Browser errors:\n" + "\n".join(errors))
        print(f"Saved {len(VIEWS)} screenshots to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000/dashboard/")
    ap.add_argument("--out", default="docs/screenshots")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--dark", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.url, a.out, a.width, a.dark))
