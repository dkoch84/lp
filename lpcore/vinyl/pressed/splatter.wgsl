// Splatter: one colour of vinyl for splatter to land on, a little thinner towards
// the rim, with splatter dye gathered round the middle.
//
// colours: vinyl, (unused), (unused), then splatter.
// num[0] how much splatter dye pools in the middle, how far out, mist, rim shade

fn body(p: vec2f) -> vec4f {
    let r = length(p);
    let turn = atan2(p.y, p.x) / (2.0 * PI) + 0.5;
    var c = vinyl(0u, p);
    let mist = fbm(p * 3.0, 40, 4) - 0.5;
    c = shade(c, 1.0 + mist * U.num[0].z);
    let rays = noise(vec2f(turn * 90.0, r * 1.5), 50, 90) * 0.6 + noise(vec2f(turn * 260.0, r * 3.0), 51, 260) * 0.4;
    let reach = U.num[0].y * (0.7 + 0.6 * noise(vec2f(turn * 40.0, 0.5), 52, 40));
    let pool = (1.0 - smoothstep(0.28, 0.28 + reach, r)) * (0.45 + 0.9 * rays);
    c = blend(c, vec4f(U.color[3].rgb, 1.0), clamp(pool * U.num[0].x, 0.0, 0.92));
    return shade(c, 1.0 - U.num[0].w * smoothstep(0.93, 1.0, r));
}
