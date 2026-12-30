// Smoke, marble and galaxy: a little dark vinyl stirred into a clear one, and
// drawn into veils and threads as it spreads.
//
// colours: vinyl, ink, second ink.
// num[0] veils, threads, bands, scale      num[1] stir, stretch round the disc, knots, second ink
// num[2] dark rim, clear middle, fine lines, unused

fn body(p0: vec2f) -> vec4f {
    let r = length(p0);
    let a = atan2(p0.y, p0.x);
    let turn = a / (2.0 * PI) + 0.5;
    let scale = U.num[0].w;

    // Coordinates that lengthen features round the disc as `around` rises:
    // they then change quickly with radius and slowly with angle.
    let around = U.num[1].y;
    let lean = 0.35 * sin(a * 2.0 + U.more.x) + 0.2 * sin(a * 3.0 + U.more.x * 1.7);
    let dir = p0 / max(r, 1e-4);
    var q = vec3f(dir * mix(r, 0.62, around) * scale * (1.0 - 0.45 * around),
                  around * (r + 0.07 * lean) * scale * 2.2);

    // Stirred twice, so threads fold over themselves.
    let stir = U.num[1].x;
    let w1 = vec3f(fbm3(q * 0.8 + 3.0, 10, 4), fbm3(q * 0.8 + 31.0, 15, 4), 0.5) - 0.5;
    let w2 = vec3f(fbm3(q * 1.1 + w1 * 3.0 * stir + 7.0, 20, 5), fbm3(q * 1.1 + w1 * 3.0 * stir + 53.0, 26, 5), 0.5) - 0.5;
    q += w2 * 2.8 * stir;

    let field = fbm3(q, 30, 6);
    let veil = smoothstep(0.42, 0.78, field);
    let where_ = smoothstep(0.36, 0.66, fbm(p0 * 1.9 + 11.0, 36, 3));

    // Threads: where the field crosses a level, drawn hair thin and broken up.
    let g = fbm3(q * 0.9 + 19.0, 42, 5);
    let line1 = exp(-pow((g - 0.5) / 0.012, 2.0));
    let line2 = exp(-pow((field - 0.56) / 0.009, 2.0));
    let threads = (line1 + 0.7 * line2) * (0.15 + 0.85 * smoothstep(0.4, 0.65, fbm3(q * 1.7 + 71.0, 48, 3)));

    // Bands: folded layers seen edge on, dark on one side and soft on the other.
    let fold = fract(field * 9.0 + g * 2.0);
    let bands = pow(fold, 2.5) * (1.0 - smoothstep(0.9, 1.0, fold)) * (0.35 + 0.65 * where_);

    // Knots: ink that hardly spread at all.
    let knots = smoothstep(0.70, 0.80, fbm3(q * 1.25 + 90.0, 54, 5)) * where_;

    let rays = noise(vec2f(turn * 420.0, r * 6.0), 58, 420) * noise(vec2f(r * 190.0, turn * 14.0), 59, 0);
    var ink = U.num[0].x * veil * (0.35 + 0.65 * where_) + U.num[0].y * threads * 0.75
            + U.num[0].z * bands + U.num[1].z * knots * 2.2 + U.num[2].z * (rays - 0.2) * 0.5;
    let rim = smoothstep(0.32, 0.95, r + (field - 0.5) * 0.35);
    ink = max(ink, 0.0) * (1.0 - U.num[2].y * (1.0 - smoothstep(0.3, 0.55, r)));
    ink += U.num[2].x * pow(rim, 1.3) * (0.75 + 0.5 * field);

    let tint = smoothstep(0.55, 0.72, fbm3(q * 0.7 + 120.0, 64, 5)) * smoothstep(0.4, 0.62, fbm(p0 * 2.3 + 77.0, 70, 3));
    let base = vinyl(0u, p0);
    return dyed(base, absorb(U.color[1].rgb, base.rgb) * ink + absorb(U.color[2].rgb, base.rgb) * tint * U.num[1].w,
                ink + 0.7 * tint * U.num[1].w);
}
