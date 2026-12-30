"""Build the assets a release ships: the source tarball, the rendered vinyl
packs, and a manifest that ties them together.

The release workflow (.github/workflows/release.yml) runs this on a tag push
and attaches the output to the GitHub Release; ``lp.update`` on a kiosk reads
the manifest back to decide what to download. Nothing here needs the app's
dependencies: git and the standard library only, so it also works from a bare
checkout.

    python -m lp.release --tag crucible-and-ruin --out dist/

Assets written to ``--out``:

    lp-<tag>.tar.gz                the checkout at that tag (git archive) plus
                                   a RELEASE file naming the tag, so a tarball
                                   install reports its release without git, and
                                   PACK_SIZES.json, the download size of each pack
    vinyl-cache-<pack>.tar.gz      one per vinyl pack (lpcore/vinyl/packs/):
                                   the PNGs under lpcore/cache/<pack>
    release-manifest.json          sha256 + size of every asset above, the
                                   sha256 of every image per pack, so an updater
                                   downloads a pack only when one of its images
                                   actually changed, and which packs a new
                                   install gets

The images are committed to git (they are what was looked at), so this packs
them straight from the checkout. A kiosk downloads the packs it has, and only
the ones that changed.

The manifest lists every pack under 'packs'. An updater from before packs reads
'cache' instead, and downloads all of it, so that holds only the packs such a
kiosk already had (BEFORE_PACKS): it keeps them, and is given no others.
"""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile

from lpcore.paths import repo_dir
from lpcore.version import RELEASE_TITLES
from lpcore.vinyl import packs

MANIFEST_NAME = 'release-manifest.json'
BEFORE_PACKS = ('marbles', 'nebula', 'clouds', 'munafo', 'mandelbrot')      # never add to this


def source_asset_name(tag):
    return f'lp-{tag}.tar.gz'


def cache_asset_name(family):
    return f'vinyl-cache-{family}.tar.gz'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def build_source_tarball(tag, out_path, repo=None, extra=None):
    """``git archive`` of ``tag`` with a RELEASE stamp (and any ``extra``
    {name: bytes}) appended.

    The archive is taken uncompressed so the stamp can be appended with
    tarfile, then gzipped in one pass; ``git archive`` itself cannot add a file
    that is not in the tree. The committed vinyl images are left out: a
    release install gets them from the per-family cache tarballs into its
    shared cache folder, so shipping them here too would only make every
    update 150 MB heavier.
    """
    repo = repo or repo_dir()
    prefix = f'lp-{tag}/'
    skip = prefix + 'lpcore/cache/'
    raw = subprocess.run(['git', '-C', repo, 'archive', '--format=tar',
                          f'--prefix={prefix}', tag],
                         capture_output=True, check=True).stdout
    with open(out_path, 'wb') as out, tarfile.open(fileobj=out, mode='w:gz') as tar:
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as src:
            for member in src:
                if member.name.startswith(skip):
                    continue
                tar.addfile(member, src.extractfile(member) if member.isfile() else None)
        for name, data in {'RELEASE': tag.encode() + b'\n', **(extra or {})}.items():
            info = tarfile.TarInfo(prefix + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def build_cache_tarball(family, cache_root, out_path):
    """Pack ``<cache_root>/<family>/*.png`` as ``<family>/<name>.png``.

    Returns {name: sha256} for the manifest, or None when the family folder has
    no images (a family the build machine never rendered is simply absent
    from the release rather than shipped empty).
    """
    folder = os.path.join(cache_root, family)
    names = sorted(n for n in os.listdir(folder)) if os.path.isdir(folder) else []
    names = [n for n in names if n.endswith('.png') and not n.startswith('.')]
    if not names:
        return None
    hashes = {}
    with tarfile.open(out_path, 'w:gz', compresslevel=1) as tar:   # PNGs don't shrink
        for name in names:
            path = os.path.join(folder, name)
            tar.add(path, arcname=f'{family}/{name}')
            hashes[name] = sha256_file(path)
    return hashes


def build(tag, out_dir, cache_root=None, repo=None, log=print):
    """Build every asset into ``out_dir`` and return the manifest dict."""
    repo = repo or repo_dir()
    cache_root = cache_root or os.path.join(repo, 'lpcore', 'cache')
    os.makedirs(out_dir, exist_ok=True)

    manifest = {
        'release': tag,
        'title': RELEASE_TITLES.get(tag, tag),
        'source': source_asset_name(tag),
        'assets': {},
        'cache': {},
        'packs': {},
    }

    sizes = {}
    for pack in packs.definitions():
        family = pack['id']
        name = cache_asset_name(family)
        hashes = build_cache_tarball(family, cache_root, os.path.join(out_dir, name))
        if hashes is None:
            log(f'  {name}: no images under {cache_root}/{family}, skipped')
            continue
        log(f'  {name}: {len(hashes)} images')
        images = {'asset': name, 'files': hashes}
        manifest['packs'][family] = {'name': pack['name'], 'default': pack['default'], **images}
        if family in BEFORE_PACKS:
            manifest['cache'][family] = images
        sizes[family] = os.path.getsize(os.path.join(out_dir, name))

    src_name = source_asset_name(tag)
    log(f'  {src_name}')
    build_source_tarball(tag, os.path.join(out_dir, src_name), repo,
                         {'PACK_SIZES.json': json.dumps(sizes).encode()})

    for name in [src_name] + [p['asset'] for p in manifest['packs'].values()]:
        path = os.path.join(out_dir, name)
        manifest['assets'][name] = {'sha256': sha256_file(path), 'size': os.path.getsize(path)}

    with open(os.path.join(out_dir, MANIFEST_NAME), 'w') as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    log(f'  {MANIFEST_NAME}')
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tag', required=True, help='the release tag to package (must exist)')
    ap.add_argument('--out', default='dist', help='output folder (default: dist/)')
    ap.add_argument('--cache', default=None,
                    help='cache root to pack (default: lpcore/cache in the checkout)')
    args = ap.parse_args(argv)
    try:
        build(args.tag, args.out, cache_root=args.cache)
    except subprocess.CalledProcessError as e:
        print(f'git archive failed: {e.stderr.decode(errors="replace").strip()}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
