"""Pressed vinyl: the effects a pressing plant makes, rendered on a GPU.

    cloudy   pellets of pigment that did not quite melt, with clear wakes
    splatter one colour, for drops of others to land on
    blend    A-side/B-side: stacked colours torn into fringes
    core     colour in colour: a small puck inside a large one
    split    halves, quarters, stripes, pinwheels
    wisp     smoke, marble and galaxy: dark vinyl stirred through clear
    torn     two-colour marble: one torn through the other, under thin smoke

Any of them can have splatter on top. Each effect is one function here, which
turns a style's params into numbers (and, from its seed, decides where things
go), and one compute shader, ``pressed/<effect>.wgsl``, which draws them at 16
samples a pixel. It runs on any Vulkan GPU through ``wgpu``
(requirements-render.txt); set ``LP_RENDER_GPU`` to part of a name to pick one.

Only ``make prerender`` comes here. Playing a record uses the committed image.

A style is a file, ``styles/pressed/<name>.json``. Its params are the keyword
arguments of its effect's function below, plus those of ``_drops`` for
splatter. Lengths are fractions of the record's radius. A colour is 0-255 rgb;
``clear``, for bare vinyl, which the image leaves mostly transparent; or rgb and
how clear it is from 0 to 1, which makes clear vinyl tinted and, in between,
milky. Ink or pellets near black want it milky: on the kiosk's dark screen they
would vanish in clear vinyl.
"""
import inspect
import math
import os
import random
import struct

from lpcore.vinyl import styles

SHADERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pressed')
CLEAR = 'clear'
_ROWS_PER_PASS = 64         # short passes, so a desktop on the same GPU stays usable


class NoGPU(RuntimeError):
    pass


def _variants_from_files():
    """(name, effect, seed, params) for every style file, in catalog order."""
    return [(e['name'], e['family'], e['seed'], styles.to_tuples(e['params'])) for e in styles.load('pressed')]


PRESSED_VARIANTS = _variants_from_files()


# --- the effects ---------------------------------------------------------------
# Each returns (three colours, up to 20 numbers, items). The shader of the same
# name says what each position means.

def cloudy(rng, dye, clear=CLEAR, pellet=None, core=1.0, rim=0.6, core_radius=0.7, core_soft=0.25,
           ragged=0.35, clusters=90, cluster_size=6, pellet_size=0.0165, pellet_density=0.8,
           rimward=0.4, wake=0.85, wake_width=1.0, wake_length=0.6, lip=0.55, smear=0.15, mist=0.5,
           streaks=0.6):
    """core and rim are how thick the dye is in the middle and at the rim;
    rimward spreads the pellets evenly at 0 and crowds them to the rim at 1;
    smear is dye the pellets shed, which shows in clear vinyl."""
    items = []
    for _ in range(clusters):
        cr = math.sqrt(rng.uniform(0.33 ** 2, 1.0)) ** (1.0 - 0.75 * rimward)
        ca = rng.uniform(-math.pi, math.pi)
        blur = min(max(0.0, rng.gauss(0.12, 0.16)), 0.7)       # how deep in the vinyl it lies
        strength = rng.uniform(0.6, 1.0)
        width = min(2.4, 1.05 * math.exp(rng.gauss(0, 0.32)))
        size = pellet_size * rng.uniform(0.8, 1.2)
        many = 1 + int(cluster_size * rng.random() ** 1.8)
        x0, y0 = cr * math.cos(ca), cr * math.sin(ca)
        group = []
        for _try in range(many * 12):
            if len(group) == many:
                break
            spread = size * 0.72 * math.sqrt(many) + size * 0.3
            x, y = x0 + rng.gauss(0, spread), y0 + rng.gauss(0, spread)
            if all(math.hypot(x - gx, y - gy) >= 1.5 * size for gx, gy in group):
                group.append((x, y))
        for x, y in group:
            items.append((math.hypot(x, y), math.atan2(y, x), size * rng.uniform(0.85, 1.12), blur,
                          rng.uniform(1.0, 1.4),
                          pellet_density * rng.uniform(0.75, 1.1) * (1 - 0.5 * blur),
                          strength / len(group) ** 0.3, width * rng.uniform(0.85, 1.2)))
    return ((clear, dye, pellet or dye),
            (core, core_radius, core_soft, ragged, rim, mist, streaks, smear,
             wake, wake_width, wake_length, lip), items)


def splatter(rng, vinyl, pool=0.0, pool_reach=0.35, mist=0.12, shade=0.12):
    """pool is how much of the first splatter colour gathers in the middle."""
    return (vinyl, vinyl, vinyl), (pool, pool_reach, mist, shade), ()


def blend(rng, middle, ring, outside, radius=0.46, soft=0.16, ring_edge=0.72, fringe=0.07,
          speckle=0.5, off_centre=0.03, spikes=1.0, grain=1.0):
    return ((middle, ring, outside),
            (radius, soft, ring_edge, fringe, speckle, off_centre, spikes, grain), ())


def core(rng, middle, outside, second=None, radius=0.62, wander=0.35, soft=0.012, line=0.45,
         ring=0.0, haze=0.18, glow=0.1):
    """second is a ring of another colour, ``ring`` wide, round the middle."""
    return ((middle, outside, second or outside),
            (radius, wander, soft, line, ring, haze, glow), ())


def split(rng, colors, wedges=(), soft=0.006, bow=0.0, hole=0.0, hole_soft=0.0, grain=0.0, bend=0.3,
          stripe=None, bulge=0.12, turn=0.0, twist=0.35, haze=0.12):
    """colors[0] is the base. Each wedge laid on it is (start, end, colour[, soft]),
    in turns of the disc; stripe is the half width of a band of colors[1]
    between colors[0] and colors[2]. bow swells the wedges, hole keeps them off
    the middle."""
    a, b = colors[0], colors[1]
    third = colors[2] if len(colors) > 2 else a
    items = []
    for start, end, color, *own in wedges:
        items.append(((start + turn) * 2 * math.pi, (end + turn) * 2 * math.pi, color,
                      own[0] if own else soft, bow, hole, hole_soft, grain))
    return ((a, b, third), (bend, 0.0 if stripe is None else 1.0, stripe or 0.0, bulge,
                            turn * 2 * math.pi, twist, haze), items)


def wisp(rng, ink, vinyl=CLEAR, second=None, veils=0.6, threads=0.5, bands=0.0, scale=2.6, stir=1.0,
         around=0.3, knots=0.0, tint=0.0, rim=0.0, clear_middle=0.0, lines=0.0):
    """around draws the ink out round the disc; tint is how much of the second ink."""
    return ((vinyl, ink, second or ink),
            (veils, threads, bands, scale, stir, around, knots, tint, rim, clear_middle, lines), ())


def torn(rng, light, dark, second, smoke, darkest, much=0.43):
    """light and dark are two shades of the first colour; much is how much of the
    second there is; smoke and darkest are what the smoke and its deepest wisps are tinted."""
    return (light, dark, second), (much, *_slot(smoke)[:3], *_slot(darkest)[:3]), ()


EFFECTS = {f.__name__: f for f in (cloudy, splatter, blend, core, split, wisp, torn)}


def _drops(rng, drops=0, drop_colors=((14, 14, 15),), drop_size=0.017, tail=0.22, tail_strength=0.8,
           tail_grain=0.6, lean=0.0, inward=0.0):
    """Splatter: how many drops, in which colours (up to three). lean throws
    them to one side, inward keeps them nearer the middle."""
    items, side = [], rng.uniform(-math.pi, math.pi)
    for _ in range(drops):
        angle = rng.gauss(side, 0.9) if rng.random() < lean else rng.uniform(-math.pi, math.pi)
        radius = math.sqrt(rng.uniform(0.33 ** 2, 1.02)) ** (1 + inward)
        size = drop_size * min(math.exp(rng.gauss(0, 0.38)), 1.7)
        length = min(tail * math.exp(rng.gauss(0, 0.6)), max(radius - 0.24, 0.02))
        items.append((radius, angle, size, length, rng.uniform(0.35, 1.0),
                      rng.randrange(len(drop_colors)), rng.uniform(1.0, 1.9), rng.uniform(0.15, 0.7)))
    colors = (list(drop_colors) * 3)[:3]
    return colors, (tail_strength, tail_grain), items


# --- the GPU --------------------------------------------------------------------

def shader_source(effect):
    """The shader and the function that feeds it: what an image depends on
    besides its params."""
    parts = []
    for name in ('common', effect):
        with open(os.path.join(SHADERS, f'{name}.wgsl')) as f:
            parts.append(f.read())
    return '\n'.join(parts)


def fingerprint(variant):
    """Everything the image of a style is made from, as text."""
    _name, effect, seed, params = variant
    return '|'.join((effect, str(seed), repr(sorted(params.items())), shader_source(effect),
                     inspect.getsource(EFFECTS[effect]), inspect.getsource(_drops)))


_device = None


def _gpu():
    global _device
    if _device is None:
        try:
            import wgpu
        except ImportError:
            raise NoGPU('pressed vinyl is rendered on a GPU: pip install -r requirements-render.txt') from None
        want = os.environ.get('LP_RENDER_GPU', '').lower()
        real = [a for a in wgpu.gpu.enumerate_adapters_sync()
                if a.info['backend_type'] == 'Vulkan' and a.info['adapter_type'] != 'CPU'
                and want in a.info['device'].lower()]
        if not real:
            raise NoGPU(f'no Vulkan GPU{" matching " + want if want else ""} to render pressed vinyl on')
        real.sort(key=lambda a: a.info['adapter_type'] != 'DiscreteGPU')
        _device = real[0].request_device_sync()
        print(f"[{real[0].info['device']}]", end=' ', flush=True)
    return _device


def _slot(color):
    """A colour as the shader takes it: linear rgb, and how clear it is."""
    r, g, b, clear = (255, 255, 255, 1.0) if color == CLEAR else (*color, 0.0)[:4]
    return [(c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4)
            for c in (r, g, b)] + [clear]


def render_rgba(variant, across):
    """The disc's square as RGBA bytes, ``across`` pixels wide, not yet cut round."""
    _name, effect, seed, params = variant
    ours = inspect.signature(_drops).parameters
    colors, nums, items = EFFECTS[effect](random.Random(seed), **{k: v for k, v in params.items() if k not in ours})
    drop_colors, tail, drops = _drops(random.Random(seed * 7919 + 1), **{k: v for k, v in params.items() if k in ours})
    device = _gpu()
    import wgpu

    head = [x for c in (*colors, *drop_colors) for x in _slot(c)]
    head += [float(x) for x in nums] + [0.0] * (20 - len(nums)) + [seed % 997, *tail, 0.0]

    def buffer(rows):
        flat = [x for row in rows for x in row] or [0.0] * 8
        return device.create_buffer_with_data(data=struct.pack(f'<{len(flat)}f', *flat),
                                              usage=wgpu.BufferUsage.STORAGE)

    uniforms = device.create_buffer(size=4 * len(head) + 16,
                                    usage=wgpu.BufferUsage.UNIFORM | wgpu.BufferUsage.COPY_DST)
    out = device.create_buffer(size=across * across * 4,
                               usage=wgpu.BufferUsage.STORAGE | wgpu.BufferUsage.COPY_SRC)
    # One layout for every effect: a shader that ignores its items still gets them.
    kinds = ('uniform', 'read-only-storage', 'read-only-storage', 'storage')
    layout = device.create_bind_group_layout(entries=[
        {'binding': i, 'visibility': wgpu.ShaderStage.COMPUTE, 'buffer': {'type': kind}}
        for i, kind in enumerate(kinds)])
    pipeline = device.create_compute_pipeline(
        layout=device.create_pipeline_layout(bind_group_layouts=[layout]),
        compute={'module': device.create_shader_module(code=shader_source(effect)), 'entry_point': 'main'})
    group = device.create_bind_group(layout=layout, entries=[
        {'binding': i, 'resource': {'buffer': b}}
        for i, b in enumerate((uniforms, buffer(items), buffer(drops), out))])
    for row in range(0, across, _ROWS_PER_PASS):
        device.queue.write_buffer(uniforms, 0, struct.pack(f'<{len(head)}f4I', *head,
                                                           len(items), len(drops), across, row))
        encoder = device.create_command_encoder()
        work = encoder.begin_compute_pass()
        work.set_pipeline(pipeline)
        work.set_bind_group(0, group)
        work.dispatch_workgroups((across + 7) // 8, _ROWS_PER_PASS // 8)
        work.end()
        device.queue.submit([encoder.finish()])
    return bytes(device.queue.read_buffer(out))


def render_surface(variant, size):
    """The style as a round pygame surface, ``size`` pixels in radius."""
    import pygame
    across = size * 2
    surf = pygame.image.frombuffer(render_rgba(variant, across), (across, across), 'RGBA').copy()
    mask = pygame.Surface((across, across), pygame.SRCALPHA)
    pygame.draw.circle(mask, (255, 255, 255, 255), (size, size), size)
    surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    return surf
