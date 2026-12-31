# Profile scenes

The README links two dark SVGs rendered by `scripts/generate.py` using the Python standard library.

| Scene | README image | Sources |
| --- | --- | --- |
| About (800 × 480) | `assets/sharp/about-dark.svg` | `art/about-scene.svg` and `art/about-motion.svg` |
| Activity (800 × 470) | `assets/sharp/activity-dark.svg` | GitHub contributions, `art/pixel-glyphs.svg`, `art/aircraft.svg` and `art/skyline-materials.svg` |

The generator inserts the motion layers at `about-motion-anchor` in the About scene. For Activity, it draws
one building and one calendar tile per UTC day. The 30 days end on the date printed below the highlighted
tile. The summary shows that date and the latest contribution date in the available data.

## Tests and local previews

Run these commands from the repository root. The fixture renders both panels into a separate preview directory.

```sh
python -B -m unittest discover -s tests -v
python -B scripts/generate.py --fixture fixtures/sample.json --out preview
```

## Daily updates

`.github/workflows/contributions.yml` runs at 06:00 UTC daily and on manual dispatch. It uses Python 3.12,
runs the tests, then passes the repository's `PROFILE_TOKEN` secret to the generator as `GITHUB_TOKEN`.
The token needs `read:user` access. The workflow commits and pushes changes to the two README images.

To fetch live data locally, set `GITHUB_TOKEN` in the environment and run the command below. The default
output directory is `assets/sharp`. Use `--out preview` to inspect the results separately.

```sh
python -B scripts/generate.py --username Fishsticks53
```

## Legacy Node renderer

The earlier four-scene layout uses separate dark and light SVGs for About, Activity, Tech stack and Portfolio.
To render all eight files into an existing directory, run `node scripts/render-scenes.mjs fixtures/sample-profile.json preview`.

```
scripts/scenes/*.mjs   draw a scene as var(--token) markup (R/P/B3/T helpers in draw.mjs)
scripts/optimize.mjs   theme it, merge shapes, drop unused CSS            (palette.mjs, animations.mjs)
scripts/render-scenes.mjs  writes <output-dir>/<scene>-<dark|light>.svg
```

To change the headline or tagline, edit `scripts/profile.mjs`. To change colours, edit `scripts/palette.mjs`.

### Text

GitHub blocks web fonts inside images, so text is drawn from Pixelify Sans outlines (`font-data.mjs`, SIL OFL 1.1).
Each glyph outline is defined once in `<defs>` and referenced with `<use>`; kerning comes from the font. Supported
characters are ASCII plus the middle dot.

### What the optimiser does (and must not change)

The output is meant to be pixel-identical to the unoptimised drawing.

1. Colour tokens become literals and paint declarations become attributes.
2. Plain rect/polygon shapes with the same paint (fill, opacity, animation class and delay) are merged into one
   `<path>`. A shape may only join an earlier group if no shape drawn in between overlaps it, so stacking order is
   unchanged. Translucent shapes only merge when disjoint (they would otherwise blend differently).
3. Inside a scaled or skewed group only non-animated shapes merge, and inside a group that is moved by an animation
   (train, planes, cat) nothing merges, because rect and path rasterisation can differ by a pixel at fractional
   device coordinates.
4. Shapes with SMIL children (`animateMotion` etc.) stay individual.
5. Only the CSS rules and keyframes a scene uses are shipped.

Compared with the unoptimised drawing this roughly halves the DOM (for example about: 1,628 to ~940 nodes), cuts the
files by about 40% raw and about 20% gzipped, and keeps every pixel (see below).

### Verifying a change

Self-tests (`node --test scripts/*.test.mjs`) cover the merge rules, text, size budgets and well-formedness. For visual
changes to the optimiser, render the unoptimised markup and the optimised SVG in a browser with animations paused at the
same times (`document.getAnimations()` plus `svg.setCurrentTime()`) and diff the screenshots; the optimised output
should match except for anti-aliasing on glyph edges.
