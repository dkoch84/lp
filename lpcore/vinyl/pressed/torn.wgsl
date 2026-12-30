// Torn: marbled vinyl of two colours. The second is torn through the first in
// streaks, under thin layers of dark smoke that each lean their own way.
//
// colours: light and dark of the first, the second.
// num[0] how much of the second, smoke rgb   num[1] darkest smoke rgb

fn h3(p: vec3i)->vec3u { var v=vec3u(p)*1664525u+1013904223u; v.x+=v.y*v.z; v.y+=v.z*v.x; v.z+=v.x*v.y; v^=v>>vec3u(16u); v.x+=v.y*v.z; v.y+=v.z*v.x; v.z+=v.x*v.y; return v; }
fn r3(p: vec3i)->vec3f { return vec3f(h3(p)>>vec3u(8u))/16777215.0; }
fn gr(i: vec3i, f: vec3f)->f32 { return dot(r3(i)*2.0-1.0, f); }
// Gradient noise, about -1..1: no squares from the lattice, unlike value noise.
fn gn(p: vec3f)->f32 {
  let i=vec3i(floor(p)); let f=fract(p); let u=f*f*f*(f*(f*6.0-15.0)+10.0);
  let a=mix(gr(i,f),gr(i+vec3i(1,0,0),f-vec3f(1,0,0)),u.x);
  let b=mix(gr(i+vec3i(0,1,0),f-vec3f(0,1,0)),gr(i+vec3i(1,1,0),f-vec3f(1,1,0)),u.x);
  let c=mix(gr(i+vec3i(0,0,1),f-vec3f(0,0,1)),gr(i+vec3i(1,0,1),f-vec3f(1,0,1)),u.x);
  let d=mix(gr(i+vec3i(0,1,1),f-vec3f(0,1,1)),gr(i+vec3i(1,1,1),f-vec3f(1,1,1)),u.x);
  return 1.5*mix(mix(a,b,u.y),mix(c,d,u.y),u.z);
}
fn rot(p: vec3f)->vec3f { return vec3f(0.8*p.y+0.6*p.z, -0.8*p.x+0.36*p.y-0.48*p.z, -0.6*p.x-0.48*p.y+0.64*p.z); }

// The fine detail fades slowly, so edges break up at every size.
fn rough(p0: vec3f, n: i32) -> f32 {
    var p = p0;
    var v = 0.0;
    var a = 0.5;
    for (var i = 0; i < n; i++) {
        v += a * gn(p);
        p = rot(p) * 2.13 + vec3f(3.1, 1.7, 5.3);
        a *= 0.54;
    }
    return v;
}

// Torn noise around 0.5, drawn out `stretch` times along `lean`.
fn field(p: vec2f, lean: f32, stretch: f32, z: f32, n: i32) -> f32 {
    let ca = cos(lean);
    let sa = sin(lean);
    let q = vec3f(vec2f((p.x * ca + p.y * sa) / stretch, -p.x * sa + p.y * ca) * 1.75, z);
    let w = vec3f(rough(q + vec3f(1.7, 9.2, 0.0), n + 1), rough(q + vec3f(8.3, 2.8, 4.0), n + 1), 0.0);
    let q2 = q + w * 1.9;
    let v = vec3f(rough(q2 * 0.9 + vec3f(3.1, 7.7, 1.0), n), rough(q2 * 0.9 + vec3f(1.3, 4.9, 6.0), n), 0.0);
    let frayed = rough(vec3f(q.x * 5.0, q.y * 13.0, z + 9.0), 4);
    return 0.5 + 0.72 * rough(q2 + v * 1.33, n + 2) + 0.035 * frayed;
}

// How solid the second colour is, `d` inside its edge: torn, and a little see-through.
fn tear(d: f32, soft: f32) -> f32 {
    return mix(1.0 - exp(-d * soft), smoothstep(0.0, 0.10, d), 0.8);
}

fn body(p0: vec2f) -> vec4f {
    let z = U.more.x + 0.3;
    let key = i32(z * 10.0);
    let ct = cos(z * 2.4);
    let st = sin(z * 2.4);
    let p = vec2f(ct * p0.x - st * p0.y, st * p0.x + ct * p0.y);

    // Smoke gathers in some places and leaves others open.
    var drift = 0.0;
    var at = vec3f(p * 1.7, z + 300.0);
    var amp = 0.5;
    for (var i = 0; i < 4; i++) {
        drift += amp * gn(at);
        at = rot(at) * 2.03 + vec3f(3.1, 1.7, 5.3);
        amp *= 0.5;
    }
    let clearing = smoothstep(-0.22, 0.30, drift);
    let thick = mix(1.0, 1.55 - 1.35 * clearing, 0.35);
    var through = 1.0;
    for (var i = 0; i < 6; i++) {
        let h = r3(vec3i(i, key, 1));
        let k = r3(vec3i(i, key, 2));
        let f = field(p + vec2f(h.z, k.x) * 4.0, (f32(i) + h.x * 0.8) * PI / 6.0, mix(1.4, 2.4, h.y), z + f32(i) * 7.3, 4);
        let amount = 0.46 * mix(1.0, thick, 0.45);
        var d = clamp((amount - f) / amount * 1.6, 0.0, 1.0);
        if (k.y >= 0.45) { d = smoothstep(0.02, 0.16, d) * (0.35 + 0.65 * d); }     // some layers tear, others fade
        through *= 1.0 - clamp(0.22 * mix(0.75, 1.15, k.z) * thick * d, 0.0, 1.0);
    }
    let smoke = 1.0 - through;

    let veil = clamp(field(p, 1.1, 1.5, z + 97.0, 4) * 1.7 - 0.22 + 0.1225 * (clearing - 0.5), 0.0, 1.0);
    var c = mix(U.color[1].rgb, U.color[0].rgb, smoothstep(0.0, 1.0, veil));

    let much = U.num[0].x;
    let a = tear(max(much + 0.03 - field(p + 7.0, 0.6, 2.7, z + 400.0, 4), 0.0), 7.0);
    let b = tear(max(much - 0.02 - field(p - 5.0, 2.0, 2.4, z + 430.0, 4), 0.0), 8.0) * 0.8;
    let e = (1.0 - exp(-max(much - 0.01 - field(p + 2.0, 1.25, 2.9, z + 460.0, 4), 0.0) * 8.0)) * 0.16;
    c = mix(c, U.color[2].rgb * (0.72 + 0.4 * veil), 1.0 - (1.0 - a) * (1.0 - b) * (1.0 - e));
    c = mix(c, U.num[0].yzw, smoke);

    // A few darker wisps, mostly where there is smoke already.
    var open = 1.0;
    for (var i = 0; i < 4; i++) {
        let h = r3(vec3i(i, key, 5));
        let f = field(p + h.yz * 5.0, h.x * PI, mix(1.8, 3.0, h.y), z + 200.0 + f32(i) * 9.1, 4);
        open *= 1.0 - 0.72 * smoothstep(0.0, 0.6, clamp((0.295 - f) / 0.295 * 2.2, 0.0, 1.0));
    }
    c = mix(c, U.num[1].xyz, (1.0 - open) * (0.25 + 0.75 * smoothstep(0.05, 0.5, smoke)));
    return vec4f(max(c, vec3f(0.0)), 1.0);
}
