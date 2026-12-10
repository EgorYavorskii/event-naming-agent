import sys, asyncio
from pathlib import Path
from playwright.sync_api import sync_playwright
out = Path(__file__).resolve().parent / 'out'; shots = out / 'png'; shots.mkdir(exist_ok=True)
names = sys.argv[1:] or sorted(p.stem for p in out.glob('*.html'))
with sync_playwright() as p:
    b = p.chromium.launch()
    for w, tag in ((1280, 'wide'), (390, 'narrow')):
        pg = b.new_page(viewport={'width': w, 'height': 900})
        for n in names:
            pg.goto(f'file://{out}/{n}.html')
            pg.screenshot(path=str(shots / f'{n}_{tag}.png'), full_page=True)
    b.close()
print('ok')
