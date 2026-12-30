// Colour in colour: a small puck pressed inside a large, clearer one. Its edge
// wanders, and shows through as a darker line where the two overlap.
//
// colours: middle, outside, second ring.
// num[0] radius, wander, softness, dark line    num[1] ring width (0 = none), haze, rim glow

fn edge_at(turn: f32, radius: f32, layer: i32) -> f32 {
    let w = noise(vec2f(turn * 3.0, 0.5), layer, 3) * 0.6 + noise(vec2f(turn * 7.0, 0.5), layer + 1, 7) * 0.3
          + noise(vec2f(turn * 17.0, 0.5), layer + 2, 17) * 0.1 - 0.5;
    return radius * (1.0 + w * U.num[0].y);
}

fn body(p0: vec2f) -> vec4f {
    let p = bend(p0, 0.04);
    let r = length(p);
    let turn = atan2(p.y, p.x) / (2.0 * PI) + 0.5;
    let haze = (fbm(p * 2.2, 40, 4) - 0.5) * U.num[1].y;
    let soft = U.num[0].z;
    var c = shade(vinyl(1u, p0), 1.0 + haze + U.num[1].z * smoothstep(0.75, 1.0, r));

    let e = edge_at(turn, U.num[0].x, 30);
    let ring = U.num[1].x;
    if (ring > 0.0) {
        let e2 = edge_at(turn, U.num[0].x + ring, 33);
        c = blend(c, shade(vinyl(2u, p0), 1.0 + haze), 1.0 - smoothstep(e2 - soft, e2 + soft, r));
        c = shade(c, 1.0 - U.num[0].w * 0.6 * exp(-pow((r - e2 + soft) / (soft * 1.6), 2.0)));
    }
    let inside = 1.0 - smoothstep(e - soft, e + soft, r);
    // Light comes through the thinner lip of the middle puck less evenly.
    let lip = exp(-pow((r - e + soft * 1.2) / (soft * 1.5), 2.0));
    let under = exp(-pow((r - e + 0.085) / 0.045, 2.0)) * 0.35 * noise(vec2f(turn * 4.0, 0.5), 60, 4);
    let middle = shade(vinyl(0u, p0), (1.0 + haze * 0.6) * (1.0 - U.num[0].w * clamp(lip + under, 0.0, 1.0)));
    return blend(c, middle, inside);
}
