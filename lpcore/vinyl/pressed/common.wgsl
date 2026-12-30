// Shared by every pressed-vinyl effect (see lpcore/vinyl/pressed.py). An effect's
// own file supplies body(): the colour and opacity of the vinyl at a point on the
// disc, with the rim at length 1. This adds splatter, and 16 samples per pixel.

struct Uniforms {
    color: array<vec4f, 6>,     // linear rgb, and how clear it is; the last three are for splatter
    num: array<vec4f, 5>,       // the effect's own settings, in its own order
    more: vec4f,                // seed, tail strength, tail grain, unused
    counts: vec4u,              // items, drops, pixels across, first row
};
struct Item { a: vec4f, b: vec4f };

@group(0) @binding(0) var<uniform> U: Uniforms;
@group(0) @binding(1) var<storage, read> items: array<Item>;
@group(0) @binding(2) var<storage, read> drops: array<Item>;
@group(0) @binding(3) var<storage, read_write> pixels: array<u32>;

const PI = 3.14159265;
const SAMPLES = 4u;             // per side

fn hash(p: vec3i) -> f32 {
    var h = u32(p.x) * 374761393u + u32(p.y) * 668265263u + u32(p.z) * 2147483647u;
    h = (h ^ (h >> 13u)) * 1274126177u;
    h = (h ^ (h >> 16u)) * 2246822519u;
    return f32((h ^ (h >> 15u)) & 0xffffffu) / 16777215.0;
}

// Value noise. `wrap` > 0 makes x repeat, for noise round the disc.
fn noise(p: vec2f, layer: i32, wrap: i32) -> f32 {
    let i = vec2i(floor(p));
    let f = fract(p);
    let u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    var x0 = i.x;
    var x1 = i.x + 1;
    if (wrap > 0) {
        x0 = ((x0 % wrap) + wrap) % wrap;
        x1 = ((x1 % wrap) + wrap) % wrap;
    }
    let z = layer + i32(U.more.x) * 131;
    return mix(mix(hash(vec3i(x0, i.y, z)), hash(vec3i(x1, i.y, z)), u.x),
               mix(hash(vec3i(x0, i.y + 1, z)), hash(vec3i(x1, i.y + 1, z)), u.x), u.y);
}

// 0..1, centred near 0.5.
fn fbm(p: vec2f, layer: i32, octaves: i32) -> f32 {
    var sum = 0.0;
    var total = 0.0;
    var amp = 0.5;
    var q = p;
    for (var o = 0; o < octaves; o++) {
        sum += amp * noise(q, layer + o, 0);
        total += amp;
        q = mat2x2f(1.6, 1.2, -1.2, 1.6) * q + vec2f(17.3, 9.1);
        amp *= 0.5;
    }
    return sum / total;
}

fn noise3(p: vec3f, layer: i32) -> f32 {
    let i = vec3i(floor(p));
    let f = fract(p);
    let u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    let z = (layer + i32(U.more.x) * 131) * 977;
    var v: array<f32, 2>;
    for (var k = 0; k < 2; k++) {
        let l = z + i.z + k;
        v[k] = mix(mix(hash(vec3i(i.x, i.y, l)), hash(vec3i(i.x + 1, i.y, l)), u.x),
                   mix(hash(vec3i(i.x, i.y + 1, l)), hash(vec3i(i.x + 1, i.y + 1, l)), u.x), u.y);
    }
    return mix(v[0], v[1], u.z);
}

fn fbm3(p: vec3f, layer: i32, octaves: i32) -> f32 {
    var sum = 0.0;
    var total = 0.0;
    var amp = 0.5;
    var q = p;
    for (var o = 0; o < octaves; o++) {
        sum += amp * noise3(q, layer + o);
        total += amp;
        q = vec3f(1.6 * q.x - 1.2 * q.y, 1.2 * q.x + 1.6 * q.y, 2.0 * q.z) + vec3f(17.3, 9.1, 4.7);
        amp *= 0.5;
    }
    return sum / total;
}

fn angle_between(a: f32, b: f32) -> f32 {
    let d = a - b;
    return d - 2.0 * PI * round(d / (2.0 * PI));
}

// The melt never runs perfectly straight.
fn bend(p: vec2f, amount: f32) -> vec2f {
    let by = vec2f(fbm(p * 2.1 + 5.0, 10, 2), fbm(p * 2.1 + 40.0, 20, 2)) - 0.5;
    return p + by * amount * smoothstep(0.1, 0.8, length(p));
}

// Bare vinyl: a faint cool grey you see the screen through, a little thicker at
// the rim. The light on it is not here: it stays still while the record turns,
// so the kiosk draws it on top (light_fans in glass.py, whose BODY this is).
const CLEAR_ALPHA = 0.28;

fn clear_vinyl(p: vec2f) -> vec4f {
    let r = length(p);
    let music = smoothstep(0.35, 0.36, r) * (1.0 - smoothstep(0.955, 0.965, r));
    let grooves = noise(vec2f(r * 900.0, 0.5), 900, 0) - 0.5;
    let edge = exp(-pow((r - 0.985) / 0.012, 2.0));
    let alpha = CLEAR_ALPHA * (1.0 + 0.4 * grooves * music) * (0.65 + 0.35 * music) + edge * 0.28;
    return vec4f(mix(vec3f(0.503, 0.604, 0.644), vec3f(0.188, 0.305, 0.332), edge), alpha);
}

// The vinyl in slot i at p, as colour and opacity: solid, clear with a tint, or
// milky in between.
fn vinyl(i: u32, p: vec2f) -> vec4f {
    let c = U.color[i];
    if (c.w <= 0.0) { return vec4f(c.rgb, 1.0); }
    let bare = clear_vinyl(p);
    let tint = max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b));
    return vec4f(mix(c.rgb, bare.rgb * mix(vec3f(1.0), c.rgb * 1.4, min(tint * 2.0, 1.0)), c.w),
                 mix(1.0, min(bare.a + 0.35 * tint, 1.0), c.w));
}

// Two colours of vinyl running into each other: part paint, part stained glass.
fn blend(a: vec4f, b: vec4f, t: f32) -> vec4f {
    let alpha = mix(a.a, b.a, t);
    let k = t * b.a / max(alpha, 1e-4);
    let glass = exp(mix(log(max(a.rgb, vec3f(0.002))), log(max(b.rgb, vec3f(0.002))), k));
    return vec4f(mix(mix(a.rgb, b.rgb, k), glass, 0.55), alpha);
}

fn shade(c: vec4f, by: f32) -> vec4f { return vec4f(c.rgb * by, c.a); }

// Dye in vinyl. It hides what is behind it the thicker it lies.
fn dyed(base: vec4f, taken: vec3f, thickness: f32) -> vec4f {
    let cover = 1.0 - exp(-2.6 * max(thickness, 0.0));
    let lit = mix(base.rgb, vec3f(0.84, 0.87, 0.88), cover * (1.0 - step(0.999, base.a)));
    return vec4f(lit * exp(-taken), base.a + (1.0 - base.a) * cover);
}

// What light through `density` of a dye leaves, for a dye that looks like
// `dye` on `clear` where it is 1 thick. A thin film of orange comes out yellow.
fn absorb(dye: vec3f, clear: vec3f) -> vec3f {
    return max(vec3f(0.0), log(max(clear, vec3f(1e-4)) / max(dye, vec3f(1e-4))));
}

// Splatter: pellets thrown on before pressing. Each leaves a grainy tail from
// where it landed (inwards) to where it stopped, and a solid head there.
fn splatter(under: vec4f, p: vec2f) -> vec4f {
    let r = length(p);
    let a = atan2(p.y, p.x);
    var c = under;
    for (var i = 0u; i < U.counts.y; i++) {
        let q = drops[i];
        let across = angle_between(a, q.a.y);
        if (abs(across) > 0.5) { continue; }
        let size = q.a.z;
        let s = r - q.a.x;
        let t = across * mix(q.a.x, r, 0.8);
        if (s > size * 3.0 || s < -q.a.w - size) { continue; }
        let n = i32(i);
        let paint = vec4f(U.color[3 + i32(q.b.y)].rgb, 1.0);

        let back = clamp(-s / q.a.w, 0.0, 1.0);
        let width = size * mix(0.95, q.b.w, back) * (0.85 + 0.4 * noise(vec2f(r * 26.0, 0.5), 60 + n, 0));
        let lines = noise(vec2f(t * 260.0, r * 9.0), 200 + n, 0);
        let grain = noise(vec2f(t * 330.0, r * 200.0), 400, 0);
        let texture = mix(0.55 + 0.6 * lines, smoothstep(0.25, 0.75, 0.5 * lines + 0.5 * grain + 0.15 * (1.0 - back)), U.more.z);
        let tail = select(0.0, 1.0, s <= 0.0) * (1.0 - smoothstep(0.55, 1.05, abs(t) / width))
                 * pow(1.0 - back, 0.7) * texture * q.b.x;

        let wob = 0.86 + 0.32 * noise(vec2f(atan2(t, s) * 1.6 + 4.0, 0.5), 700 + n, 0);
        let head = length(vec2f(t, s / q.b.z)) / (size * wob);
        let solid = 1.0 - smoothstep(0.8, 1.08, head);
        c = blend(c, paint, clamp(max(tail * U.more.y, solid), 0.0, 1.0));
    }
    return c;
}

fn to_srgb(c: vec3f) -> vec3f {
    return select(1.055 * pow(c, vec3f(1.0 / 2.4)) - 0.055, c * 12.92, c <= vec3f(0.0031308));
}

@compute @workgroup_size(8, 8)
fn main(@builtin(global_invocation_id) id: vec3u) {
    let across = U.counts.z;
    let row = id.y + U.counts.w;
    if (id.x >= across || row >= across) { return; }
    var sum = vec4f(0.0);
    for (var j = 0u; j < SAMPLES; j++) {
        for (var i = 0u; i < SAMPLES; i++) {
            let at = vec2f(vec2u(id.x, row)) + (vec2f(vec2u(i, j)) + 0.5) / f32(SAMPLES);
            let p = at / f32(across) * 2.0 - 1.0;
            let c = splatter(body(p), p);
            sum += vec4f(c.rgb * c.a, c.a);
        }
    }
    let c = to_srgb(clamp(sum.rgb / max(sum.a, 1e-4), vec3f(0.0), vec3f(1.0)));
    let b = vec3u(round(c * 255.0));
    pixels[row * across + id.x] = b.x | (b.y << 8u) | (b.z << 16u) | (u32(round(clamp(sum.a / f32(SAMPLES * SAMPLES), 0.0, 1.0) * 255.0)) << 24u);
}
