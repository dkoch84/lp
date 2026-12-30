// Cloudy: pellets of pigment that did not quite melt. Each holds back the dye as
// the puck spreads, leaving a pale U round its inward side and a clear wake out
// to the rim. Everything here is a thickness of dye until the last line.
//
// colours: clear vinyl, dye, pellet.  num[0] core, core radius, softness, raggedness
// num[1] rim, mist, streaks, smear    num[2] wake depth, width, length, lip
// items: a = radius, angle, size, blur   b = stretch, density, wake, wake width

fn body(p0: vec2f) -> vec4f {
    let p = bend(p0, 0.05);
    let r = length(p);
    let a = atan2(p.y, p.x);
    let turn = a / (2.0 * PI) + 0.5;

    // The dyed middle, thinning towards the rim along a ragged edge.
    let lobes = noise(vec2f(turn * 9.0, 0.5), 30, 9) * 0.6 + noise(vec2f(turn * 23.0, 0.5), 31, 23) * 0.4;
    let edge = U.num[0].y + (lobes - 0.5) * U.num[0].w;
    var density = mix(U.num[0].x, U.num[1].x, smoothstep(edge - U.num[0].z, edge + U.num[0].z, r));

    // Soft cloud through the dye, and fine streaks drawn out along the flow.
    let mist = (fbm(p * 4.0, 40, 5) - 0.5) * 0.97;
    density *= max(0.0, 1.0 + mist * 2.0 * U.num[1].y);
    let streak = noise(vec2f(turn * 150.0, r * 3.0), 50, 150) * 0.6
               + noise(vec2f(turn * 410.0, r * 5.0), 51, 410) * 0.4 - 0.5;

    var keep = 1.0;          // how much of the dye the wakes leave
    var piled = 0.0;         // dye pushed up ahead of them
    var solid = 0.0;         // the pellets themselves
    var smear = 0.0;         // dye they shed on the way out
    for (var i = 0u; i < U.counts.x; i++) {
        let q = items[i];
        let across = angle_between(a, q.a.y);
        if (abs(across) > 0.6) { continue; }
        let s = r - q.a.x;                    // outwards
        let t = across * mix(q.a.x, r, 0.75); // sideways
        let size = q.a.z;
        let blur = q.a.w;
        if (s < -6.0 * size) { continue; }

        // The wake: a U round the inward side of the pellet, open to the rim.
        let nose = 1.9 * size * q.b.w;
        let back = max(s + nose, 0.0);
        let half_width = nose * U.num[2].y * (sqrt(min(back / nose, 1.6)) + 0.16 * back / (nose + back * 0.5));
        let f = abs(t) / max(half_width, 1e-5);
        let soft = 0.16 + 0.5 * blur + 0.5 * smoothstep(0.0, U.num[2].z, s);
        let inside = (1.0 - smoothstep(1.0 - soft, 1.0 + soft, f)) * smoothstep(0.0, nose * (0.25 + blur), back);
        let fade = exp(-max(s, 0.0) / (U.num[2].z * (0.6 + 0.8 * hash(vec3i(i32(i), 3, 7)))));
        let depth = U.num[2].x * q.b.z * fade * (1.0 + streak * U.num[1].z);
        keep *= 1.0 - clamp(depth * inside, 0.0, 0.97);

        // Its bright lip, sharpest at the nose, and the dye banked up outside.
        let near = exp(-max(s, 0.0) / (size * 5.0)) * smoothstep(0.0, nose * 0.3, back);
        let lip = exp(-pow((f - 0.93) / (0.13 + 0.25 * blur), 2.0)) * near;
        keep *= 1.0 - clamp(U.num[2].w * q.b.z * lip * (1.0 - blur), 0.0, 0.9);
        let front = length(vec2f(t, s + nose * 0.25)) / nose;
        piled += 0.16 * q.b.z * exp(-pow((front - 1.5) / 0.4, 2.0)) * (1.0 - smoothstep(-nose, size, s));

        let tail = clamp(s / (size * (4.0 + 9.0 * hash(vec3i(i32(i), 5, 1)))), 0.0, 1.0);
        if (s > 0.0 && tail < 1.0) {
            let thin = abs(t) / (size * mix(1.0, 0.55, tail));
            smear = max(smear, (1.0 - tail) * (1.0 - smoothstep(0.55, 1.15, thin)) * (0.8 + 0.9 * streak));
        }

        // The pellet, squeezed a little longer than it is wide.
        let body = length(vec2f(t, s / q.b.x)) / size;
        let round_edge = 0.18 + 0.7 * blur;
        solid = max(solid, q.b.y * (1.0 - smoothstep(1.0 - round_edge, 1.0 + round_edge, body))
                           * (0.82 + 0.3 * smoothstep(0.2, 0.95, body)));
    }
    density = (density * keep * (1.0 + piled) + smear * U.num[1].w) * (1.0 + streak * 0.3 * U.num[1].z * smoothstep(0.35, 0.95, r));

    let white = vec3f(0.84, 0.87, 0.88);
    let thick = max(density, 0.0);
    return dyed(vinyl(0u, p0), absorb(U.color[1].rgb, white) * thick + absorb(U.color[2].rgb, white) * solid,
                thick + 2.0 * solid);
}
