# Arch packages

The packages, all built from one snapshot of this repo:

| Package | Installs |
|---|---|
| `lp-core` | `lpcore`, plus pygame-ce and python-vlc (not in the Arch repos) under `/usr/lib/lp/vendor` |
| `lp-vinyl-marbles`, `-nebula`, `-clouds`, `-munafo` | the default vinyl packs, which `lp-core` depends on |
| `lp-vinyl-mandelbrot`, `-cloudy`, `-splatter`, `-blend`, `-core`, `-split`, `-wisp`, `-torn` | the optional packs: `pacman -S lp-vinyl-cloudy`, then restart lp-deck |
| `lp-deck` | the desktop player: `/usr/bin/lp-deck`, a desktop entry and icon |
| `lp-studio` | the vinyl-style editor: `/usr/bin/lp-studio`, a desktop entry and icon |

The kiosk (`lp`) is not packaged; it installs as described in `deploy/DEPLOYMENT.md`.
`lp-deck` carries the `lp` Python package only because its Video... button runs
`python -m lp.video`.

## Building

```bash
make package                       # build into pkg/arch/<name>/
make package ARGS=--bump-rel       # rebuild the same commit under a new pkgrel
make package ARGS="--repo DIR"     # publish into the pacman repo directory DIR
```

`pkgver` is `0.r<commit count>` and is written into every PKGBUILD, since
`lp-deck` and `lp-studio` depend on the matching `lp-core`. The source is a
snapshot of the working tree (`git stash create` plus `git archive`), so
uncommitted changes ship and untracked files do not. The build fetches the two
bundled wheels with pip, so it needs network access.

To publish on every build, copy `release.local.example` to `release.local`
(untracked) and set the repo directory and database name there.

## At runtime

- lp-deck keeps its library and state in `$XDG_DATA_HOME/lp-deck` and reads
  `~/.config/lp/config.yml`.
- lp-studio saves templates in `$XDG_DATA_HOME/lp-studio/templates`. Ship writes a
  style into an lp checkout for committing, so it is enabled only when lp-studio
  starts with `LP_REPO=/path/to/lp`.
- The bundled pygame-ce is built for one Python minor version: after a Python
  upgrade, rebuild the packages.
