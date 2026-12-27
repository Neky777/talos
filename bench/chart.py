"""Write the README chart from the archived library repeat. Run from the TALOS root."""

import json
from pathlib import Path
from statistics import geometric_mean, median

bench = Path(__file__).resolve().parent
series = json.loads((bench / "results/v04-rc3-library-repeat.json").read_text())


def ratio(case):
    samples = case["samples_ms"]
    return median(samples["release"]) / median(samples["talos"])


rows = sorted(((name, ratio(case)) for name, case in series["cases"].items()),
              key=lambda row: -row[1])
mean = geometric_mean(value for _, value in rows)
svg = ['''<svg xmlns="http://www.w3.org/2000/svg" width="960" height="556" viewBox="0 0 960 556"
     role="img" aria-labelledby="title desc">
<title id="title">ICHOR library replay speedup on Apple M1 Pro</title>
<desc id="desc">Median Blood release time divided by median profiled TALOS time. Higher is faster. The linked report lists the numbers.</desc>
<rect width="960" height="556" fill="#090a0c"/>
<g fill="#f4f4f6" font-family="ui-monospace, Menlo, Consolas, monospace" font-size="16">
<text x="38" y="46" font-weight="bold" letter-spacing="2" fill="#ffd067">TALOS</text>
<text x="134" y="46">ICHOR library replays</text>
<text x="922" y="46" text-anchor="end" fill="#b8bbc4">Apple M1 Pro</text>''']


def x(value):
    return 158 + 444 * (value - 1)


for value in (1, 1.5, 2, 2.5):
    p = x(value)
    svg.append(f'<path stroke="#303237" d="M{p} 108V480"/>')
    svg.append(f'<text x="{p}" y="92" text-anchor="middle" fill="#b8bbc4">{value:.1f}×</text>')
for index, (name, value) in enumerate(rows):
    y = 126 + index * 28
    svg.append(f'<text x="38" y="{y+5}">{name}</text>')
    svg.append(f'<path stroke="#ffd067" stroke-width="8" d="M158 {y}H{x(value):.2f}"/>')
    svg.append(f'<text x="922" y="{y+5}" text-anchor="end">{value:.2f}×</text>')
svg.append(f'''<path stroke="#303237" d="M38 496H922"/>
<text x="38" y="531" fill="#b8bbc4">Blood release / TALOS {series["talos"]} profiled  ·  {series["runs"]} runs</text>
<text x="922" y="531" text-anchor="end">Geometric mean  {mean:.2f}×</text>
</g></svg>''')
(bench / "replays.svg").write_text("\n".join(svg) + "\n")
