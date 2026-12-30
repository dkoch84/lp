# Vinyl styles

Every album gets a random style until you pick one. Pick from the vinyl page in the web UI (for every album, or just the one playing) or in lp-deck (for an album, an artist, or everything). Star the ones you like to show only those.

## Styles

- **Black**
- **Colored**: 24 colours.
- **Clear**: see-through, so the screen shows behind it. Light catches its grooves in fans that stay still while it turns, with a little rainbow at their edges.
- **Album art**: a picture disc of the cover.
- **The styles in your vinyl packs**, below.
- **Pattern disc**: any style from a pack as the whole disc.

## Packs

| Pack | Styles | Size | New installs |
|---|---|---|---|
| **Marbles** | 15 translucent marbles: teal, purple, pink, crimson, oxblood, copper, amber, mustard, olive, emerald, seafoam, aqua, cobalt, magenta and smoke | 31 MB | yes |
| **Nebula** | 19 swirls: galaxies, molten, oil spill, absinthe and more | 37 MB | yes |
| **Clouds** | 12 pastel skies | 4 MB | yes |
| **Deep Zoom** | 3 Mandelbrot renders zoomed to `2.7×10⁻²²`. The full-size archives and the GPU engine that made them live in [bongsweat](https://github.com/dkoch84/bongsweat) | 14 MB | yes |
| **Mandelbrot** | 84: 7 zoom spots in 12 colour schemes | 93 MB | no |
| **Cloudy Effect** | 12: pellets of pigment with clear wakes behind them | 23 MB | no |
| **Splatter** | 8: drops with grainy tails | 11 MB | no |
| **A-Side B-Side** | 8: stacked colours torn into fringes | 12 MB | no |
| **Color in Color** | 8: a small puck pressed inside a larger one | 7 MB | no |
| **Split** | 12: halves, quarters, stripes, pinwheels | 7 MB | no |
| **Smoke and Galaxy** | 8: dark vinyl stirred through clear | 19 MB | no |
| **Two-Color Marbles** | 12: one colour torn through another, under thin smoke | 27 MB | no |

On the kiosk, install and remove packs under **Vinyl packs** on the vinyl page. A removed pack leaves every list and the random pick, and updates do not bring it back. Stars and saved looks that use it are kept: those records are black until you install it again.

lp-deck on Arch gets packs as packages, `lp-vinyl-<pack>`. A git checkout always has all of them.

## Labels

- Album art, one of 10 plain colours, or any style from a pack.
- Artist and album on the label: none, curved, straight or blocky, with your own font and colours.
- The label's outer ring, up to the grooves, takes a colour that goes with the label or with the vinyl: the hue across from its main one, or a second hue it really has. Grey stays grey. It can be turned off.

## On top of any style

- **Effects**: glass, deep edge, rim light.
- **Grooves**: auto, shine, shadow or smooth.
- **Brightness**.
- **Frame and panel colours**: the background around the cover and the record. Pure black suits a cover with a dark edge.

The grooves mark each track on the album, and the needle follows them as it plays.

## The images

The fractal styles are rendered once and committed under `lpcore/cache/`, a folder per pack, so nothing is rendered on the kiosk. After changing a style, `make prerender` re-renders just that one; commit the image with the code.

A pack is a file in `lpcore/vinyl/packs/` (its name, whether new installs get it, and which family of styles it holds) and the folder of images with the same id. Each release carries every pack as its own download. `make pack-previews` redraws the strips the web UI shows for them.

## Making a style

New styles are designed in lp-studio (`make studio`).

- **Smoke colours need a ramp.** A smoke style only reads as smoke on a big screen when its colours step down in brightness: body light, body deep at about 72% of it, smoke ink at about 25%, accent ink at about 9%. With the ramp linked (the default), you pick the light colour and the rest follow. lp-studio warns when a ramp or a render is too flat.
- **Ship writes a style file.** Smoke, clouds and nebula styles live as JSON in `lpcore/vinyl/styles/nebula/`, one file per style. Ship writes the file and renders its image; commit both. The style joins the pack for its family. The `order` field sets where the style sits in the catalog (the marbles run round the colour wheel).
- **Pressed vinyl** (the last seven packs) imitates what pressing plants do. Each style is a file in `lpcore/vinyl/styles/pressed/`; the settings of each effect are the arguments of its function in `lpcore/vinyl/pressed.py`, and any effect can have splatter on top. A colour can be `"clear"`, the same see-through vinyl as the Clear style, or partly clear (milky). They are drawn by shaders, so `make prerender` needs a Vulkan GPU and `pip install -r requirements-render.txt` for them; with two GPUs, `LP_RENDER_GPU=arc` picks one by name.
- **Mandelbrot and colour styles** still go into `lpcore/vinyl/catalog.py`: Export gives you the lines to paste.
