// A-side/B-side: pucks of different colours stacked and pressed as one. The
// upper one is pushed out into a ring that tears into fringes over the colour
// beneath.
//
// colours: middle, ring, outside.
// num[0] middle radius, its softness, ring's outer radius, fringe length
// num[1] speckle, off-centre, spikes, grain

fn body(p0: vec2f) -> vec4f {
    let lean = U.more.x * 2.4;
    let p = bend(p0, 0.05) + U.num[1].y * vec2f(cos(lean), sin(lean));
    let r = length(p);
    let turn = atan2(p.y, p.x) / (2.0 * PI) + 0.5;
    let slow = noise(vec2f(turn * 5.0, 0.5), 30, 5) * 0.65 + noise(vec2f(turn * 11.0, 0.5), 31, 11) * 0.35 - 0.5;
    let grain = noise(p0 * 330.0, 40, 0) - 0.5;

    let ring = vinyl(1u, p0);

    // Middle to ring: a smooth, dusty fade.
    let inner = U.num[0].x + slow * 0.07;
    let to_ring = smoothstep(inner, inner + U.num[0].y, r + grain * 0.05 * U.num[1].w * smoothstep(0.0, 0.1, r - inner));
    let depth = 0.86 + 0.28 * fbm(vec2f(r * 5.0, turn * 3.0) + p * 1.2, 45, 3);
    var c = blend(shade(vinyl(0u, p0), depth), ring, to_ring);

    // Ring to outside: torn along the flow into fringes, with a few long rips.
    let fine = noise(vec2f(turn * 330.0, r * 5.0), 50, 330) * 0.45 + noise(vec2f(turn * 120.0, r * 3.0), 51, 120) * 0.55 - 0.5;
    let rip = pow(noise(vec2f(turn * 43.0, 0.5), 52, 43), 7.0) + 0.6 * pow(noise(vec2f(turn * 97.0, 0.5), 53, 97), 8.0) - 0.12;
    let outer = U.num[0].z + slow * 0.3 * U.num[1].z + rip * 0.55 * U.num[1].z;
    let tear = r - outer + fine * U.num[0].w * 1.5;
    let to_outside = smoothstep(-U.num[0].w * 0.6, U.num[0].w * 0.8, tear);

    // Past the tear the ring's colour survives as fine threads along the flow,
    // thickest near it, over a faint paper grain.
    let past = max(r - outer, 0.0);
    let drawn = noise(vec2f(turn * 520.0, r * 16.0), 60, 520) * 0.5 + noise(vec2f(turn * 210.0, r * 11.0), 61, 210) * 0.5;
    let patches = fbm(p * 4.0, 80, 4);
    let left = smoothstep(0.50, 0.85, drawn * 0.65 + patches * 0.45) * (0.35 + 0.65 * exp(-past / 0.12));
    let paper = 0.10 * (fbm(p0 * 70.0, 70, 3) - 0.25);
    let outside = blend(shade(vinyl(2u, p0), depth), ring, clamp((left + paper) * U.num[1].x, 0.0, 0.8));
    c = blend(c, outside, to_outside);
    return c;
}
