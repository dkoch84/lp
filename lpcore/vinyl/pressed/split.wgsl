// Split: pucks cut into pieces before pressing, so the colours meet along seams
// that bow as the vinyl spreads. Halves, quarters, stripes, pinwheels.
//
// colours: base, second, third.
// num[0] seam bend, stripes (0 = wedges), stripe half width, bulge round the label
// num[1] stripe angle, twist, haze
// items: a = start angle, end angle, colour, softness
//        b = bow, inner radius (0 = none), inner softness, grain

fn body(p0: vec2f) -> vec4f {
    let p = bend(p0, 0.03 + 0.09 * U.num[0].x);
    let r = length(p);
    let a = atan2(p.y, p.x);
    let grain = noise(p0 * 300.0, 40, 0) - 0.5 + 0.6 * (noise(p0 * 90.0, 41, 0) - 0.5);
    let haze = 1.0 + (fbm(p * 2.0, 45, 3) - 0.5) * U.num[1].z;

    if (U.num[0].y > 0.0) {
        let turned = U.num[1].x + U.num[1].y * (r - 0.6);
        let x = p.x * cos(turned) + p.y * sin(turned);
        let y = -p.x * sin(turned) + p.y * cos(turned);
        let half = U.num[0].z + U.num[0].w * exp(-pow(y / 0.36, 2.0)) + 0.05 * smoothstep(0.7, 1.0, abs(y));
        let side = select(vinyl(0u, p0), vinyl(2u, p0), x > 0.0);
        return blend(shade(vinyl(1u, p0), haze), shade(side, haze), smoothstep(-0.008, 0.008, abs(x) - half));
    }

    var c = vinyl(0u, p0);
    let out = clamp((r - 0.3) / 0.7, 0.0, 1.0);
    for (var i = 0u; i < U.counts.x; i++) {
        let q = items[i];
        let middle = 0.5 * (q.a.x + q.a.y);
        let half = 0.5 * (q.a.y - q.a.x) + q.b.x * sin(PI * pow(out, 0.8)) ;
        let from_seam = (half - abs(angle_between(a, middle))) * r;     // inwards
        let soft = 0.004 + q.a.w * (0.4 + 0.6 * out);
        var cover = smoothstep(-soft, soft, from_seam + grain * q.b.w * soft * 1.6);
        if (q.b.y > 0.0) {
            let arch = q.b.y + 0.10 * pow(abs(angle_between(a, middle)) / max(half, 0.05), 2.0);
            cover *= smoothstep(arch, arch + 0.006 + q.b.z, r + grain * q.b.w * q.b.z * 0.9);
        }
        c = blend(c, vinyl(u32(q.a.z), p0), cover);
    }
    return shade(c, haze);
}
