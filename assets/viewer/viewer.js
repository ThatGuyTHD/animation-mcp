/* Scene viewer for Animation MCP scenes (animmcp-scene-viewer/1). No dependencies.
 *
 * window.SCENE (data.js) holds one frame per game-camera sample (the game's frame rate on the real
 * clock): the story time, every actor's parts as world CFrames, and the game camera. The viewer shows
 * those frames and nothing in between, as the game does: playing at 1x walks them at the game's rate
 * (the slow motion is in the frames), 1/2x and 1/4x repeat them, scrubbing lands on the nearest one.
 * Each frame is drawn as render_shot draws it (R6 boxes and a cylinder head with a depth buffer, the
 * same palette, light, floor grid, fog and outlines), so a viewer frame and a render_shot frame of the
 * same sample agree. The timeline shows the clock (the slow-motion map), beats, shots, each actor's
 * clips, pins, seams and markers, and the readability findings of the camera on screen, in real or
 * story time. window.viewer exposes the state for automated checks.
 */
(function () {
  "use strict";

  const D = window.SCENE;
  const $ = (id) => document.getElementById(id);
  // names and messages come from the scene: escape them wherever they become HTML
  const esc = (t) => String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  if (!D || D.format !== "animmcp-scene-viewer/1") {
    $("error").hidden = false;
    $("error").textContent = "data.js is missing or not a scene viewer file; export it again with export_scene_viewer.";
    return;
  }

  // ---------------------------------------------------------------- math
  const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
  function quatMat(q) { // column-major 3x3; columns: right (x), up (y), back (z)
    const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1; // the data rounds quaternions; normalise as Python does
    const x = q[0] / l, y = q[1] / l, z = q[2] / l, w = q[3] / l;
    return [
      1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w),
      2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w),
      2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y),
    ];
  }
  const v3 = {
    sub: (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]],
    add: (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]],
    scale: (a, s) => [a[0] * s, a[1] * s, a[2] * s],
    dot: (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2],
    cross: (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]],
    len: (a) => Math.hypot(a[0], a[1], a[2]),
    norm: (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; },
  };
  function lookAt(eye, target) { // Roblox CFrame.lookAt: -Z towards the target, +Y up
    const back = v3.norm(v3.sub(eye, target));
    let right = v3.cross([0, 1, 0], back);
    if (v3.len(right) < 1e-6) right = [1, 0, 0];
    right = v3.norm(right);
    return { p: eye, m: [...right, ...v3.cross(back, right), ...back] };
  }

  // ---------------------------------------------------------------- the clock (game_context.Clock)
  const SEG = D.clock.segments; // [r0, r1, s0, s1, a, b]
  const rampArea = (u) => u * u * u - 0.5 * u * u * u * u; // the integral of smoothstep
  function segStory(g, r) {
    const d = g[1] - g[0];
    if (d <= 0) return g[3];
    const x = clamp(r - g[0], 0, d);
    if (g[4] === g[5]) return g[2] + g[4] * x;
    return g[2] + g[4] * x + (g[5] - g[4]) * d * rampArea(x / d);
  }
  function segScale(g, r) {
    const d = g[1] - g[0];
    if (d <= 0 || g[4] === g[5]) return g[5];
    const u = clamp((r - g[0]) / d, 0, 1);
    return g[4] + (g[5] - g[4]) * (u * u * (3 - 2 * u));
  }
  function findSeg(r) {
    if (r <= SEG[0][0]) return SEG[0];
    let lo = 0, hi = SEG.length - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (SEG[mid][1] < r) lo = mid + 1; else hi = mid; }
    return SEG[lo];
  }
  const DUR = D.clock.duration, SEND = D.clock.story_end;
  function story(r) {
    if (r <= 0) return r;
    if (r >= DUR) return SEND + (r - DUR);
    return segStory(findSeg(r), r);
  }
  function real(s) { // the earliest real time story reaches s
    if (s <= 0) return s;
    if (s >= SEND) return DUR + (s - SEND);
    for (const g of SEG) {
      if (g[3] >= s && g[3] > g[2]) {
        if (g[2] >= s) return g[0];
        let lo = g[0], hi = g[1];
        for (let k = 0; k < 48; k++) { const mid = (lo + hi) / 2; if (segStory(g, mid) < s) lo = mid; else hi = mid; }
        return hi;
      }
    }
    return DUR;
  }
  function speedAfter(r) { // the story speed of the motion that starts at r
    if (r < 0 || r >= DUR) return 1;
    let i = 0;
    while (i + 1 < SEG.length && SEG[i + 1][0] <= r) i++;
    return segScale(SEG[i], r);
  }
  const WINDOWS = Object.entries(D.clock.windows).map(([name, w]) => ({ name, ...w })).sort((a, b) => a.rStart - b.rStart);
  function windowAt(r) {
    return WINDOWS.find((w) => w.rStart - 1e-9 <= r && r <= w.rEnd + 1e-9 && w.rEnd > w.rStart) || null;
  }

  // ---------------------------------------------------------------- frames
  const RATE = D.rate, R0 = D.r0, N = D.frames, RLAST = R0 + (N - 1) / RATE;
  const timeOf = (k) => R0 + k / RATE;
  const nearestFrame = (r) => clamp(Math.round((r - R0) * RATE), 0, N - 1);
  const firstFrameFrom = (r) => clamp(Math.ceil((r - R0) * RATE - 1e-6), 0, N - 1);
  const ACTORS = D.actors;
  function partAt(ai, pi, k) {
    const a = ACTORS[ai], flat = D.poses[a.name], o = (k * a.parts.length + pi) * 7;
    return { p: [flat[o], flat[o + 1], flat[o + 2]], q: [flat[o + 3], flat[o + 4], flat[o + 5], flat[o + 6]] };
  }
  const CAM = D.camera || null;
  function gameCamera(k) {
    const o = k * 7, f = CAM.rows;
    return { p: [f[o], f[o + 1], f[o + 2]], m: quatMat([f[o + 3], f[o + 4], f[o + 5], f[o + 6]]), fov: CAM.fov[k],
      shot: CAM.shot_names[CAM.shot[k]] };
  }

  // ---------------------------------------------------------------- state
  const state = {
    k: 0, clock: R0, playing: false, rate: 1, axis: "real", loop: false,
    camera: CAM ? "game" : "orbit",
    orbit: { target: [0, 3, 0], yaw: 0.6, pitch: 0.25, dist: 18 },
    view: { v0: 0, v1: 1 }, // the timeline's visible range in the current axis
  };
  const now = () => timeOf(state.k);
  const cameras = []; // {id, label, group}
  if (CAM) {
    cameras.push({ id: "game", label: "Game camera", group: "Game" });
    for (const shot of D.shots || []) {
      if (!cameras.some((c) => c.id === "shot:" + shot.name)) cameras.push({ id: "shot:" + shot.name, label: shot.name, group: "Shot cameras" });
    }
  }
  for (const name of Object.keys(D.saved_cameras || {})) cameras.push({ id: "saved:" + name, label: name, group: "Saved cameras" });
  cameras.push({ id: "orbit", label: "Free orbit", group: "Free" });

  function currentCamera() {
    const id = state.camera;
    if (id === "game" && CAM) return gameCamera(state.k);
    if (id.startsWith("shot:") && CAM) { // render_shot's {shot}: that shot's camera, held at its ends
      const shot = D.shots.find((s) => s.name === id.slice(5));
      return { ...gameCamera(clamp(state.k, nearestFrame(shot.r0), nearestFrame(shot.r1))), shot: shot.name };
    }
    if (id.startsWith("saved:")) {
      const c = D.saved_cameras[id.slice(6)];
      return { p: c.row.slice(0, 3), m: quatMat(c.row.slice(3)), fov: c.fov, shot: id.slice(6) };
    }
    const o = state.orbit, cp = Math.cos(o.pitch);
    const eye = v3.add(o.target, [o.dist * cp * Math.sin(o.yaw), o.dist * Math.sin(o.pitch), o.dist * cp * Math.cos(o.yaw)]);
    return { ...lookAt(eye, o.target), fov: 50, shot: "orbit" };
  }
  function actorsCentre() {
    let c = [0, 0, 0];
    ACTORS.forEach((a, ai) => { c = v3.add(c, partAt(ai, 0, state.k).p); });
    return v3.scale(c, 1 / Math.max(1, ACTORS.length));
  }
  function frameActors() {
    const c = actorsCentre();
    let span = 4;
    ACTORS.forEach((a, ai) => a.parts.forEach((_, pi) => { span = Math.max(span, v3.len(v3.sub(partAt(ai, pi, state.k).p, c)) + 2); }));
    state.orbit.target = c;
    state.orbit.dist = span / Math.tan((50 * Math.PI / 180) / 2) * 1.15;
  }

  // ---------------------------------------------------------------- WebGL
  const canvas = $("view");
  const gl = canvas.getContext("webgl", { antialias: false, depth: true, preserveDrawingBuffer: true, alpha: false });
  if (!gl) {
    $("error").hidden = false;
    $("error").textContent = "This browser has no WebGL; the timeline still works.";
  }
  function compile(vs, fs) {
    const make = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    const p = gl.createProgram();
    gl.attachShader(p, make(gl.VERTEX_SHADER, vs));
    gl.attachShader(p, make(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {}, a = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
      const info = gl.getActiveUniform(p, i); u[info.name] = gl.getUniformLocation(p, info.name);
    }
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES); i++) {
      const info = gl.getActiveAttrib(p, i); a[info.name] = gl.getAttribLocation(p, info.name);
    }
    return { p, u, a };
  }
  const HP = "#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif\n";

  // Colours are worked in 0..255 and truncated where render_shot truncates (int()), so a viewer frame
  // and a render_shot frame of the same sample differ only at edges and by rounding (float32 here).
  let progs = null, meshes = null, quad = null;
  function initGL() {
    progs = {
      // Sky and floor per pixel, as render_shot: the floor is the plane y = floorY seen from above, an
      // infinite grid (lines every 2 studs, major every 10) fogged to the horizon; parts draw over it.
      background: compile(
        "attribute vec2 pos; void main(){ gl_Position = vec4(pos, 0.0, 1.0); }",
        HP + [
          "uniform vec3 eye, look, right, up; uniform vec2 tanXY, size; uniform float floorY;",
          "const vec3 SKY_TOP = vec3(22.0, 24.0, 30.0); const vec3 SKY_BOTTOM = vec3(44.0, 48.0, 58.0);",
          "const vec3 FLOOR = vec3(58.0, 61.0, 70.0); const vec3 LINE = vec3(92.0, 97.0, 110.0);",
          "const vec3 MAJOR = vec3(124.0, 130.0, 146.0); const vec3 FOG = vec3(44.0, 48.0, 58.0);",
          "float nearest(float v){ return abs(v - floor(v + 0.5)); }",
          "void main(){",
          "  float px = gl_FragCoord.x, py = size.y - gl_FragCoord.y;", // pixel centres, y down as in an image
          "  vec3 d = look + right * ((2.0 * px / size.x - 1.0) * tanXY.x) + up * ((1.0 - 2.0 * py / size.y) * tanXY.y);",
          "  vec3 c;",
          "  if (d.y < -1e-9 && eye.y > floorY) {",
          "    float t = (floorY - eye.y) / d.y; vec2 xz = eye.xz + d.xz * t;",
          "    float dist = t * length(d); float width = 0.012 * dist + 0.02;",
          "    bool major = min(nearest(xz.x / 10.0), nearest(xz.y / 10.0)) * 10.0 < width;",
          "    bool line = min(nearest(xz.x / 2.0), nearest(xz.y / 2.0)) * 2.0 < width;",
          "    vec3 base = major ? MAJOR : (line ? LINE : FLOOR);",
          "    c = floor(base + (FOG - base) * min(1.0, dist / 160.0));",
          "  } else {",
          "    c = floor(SKY_TOP + (SKY_BOTTOM - SKY_TOP) * (py - 0.5) / max(1.0, size.y - 1.0));",
          "  }",
          "  gl_FragColor = vec4(c / 255.0, 1.0);",
          "}"].join("\n")),
      body: compile([
          "attribute vec3 pos; attribute vec3 normal; uniform mat4 vp; uniform mat3 rot; uniform vec3 halfSize; uniform vec3 at;",
          "varying vec3 n;",
          "void main(){ n = rot * (normal / halfSize); gl_Position = vp * vec4(rot * (pos * halfSize) + at, 1.0); }"].join("\n"),
        HP + [
          "uniform vec3 base, keyDir, fillDir; uniform float idMode; uniform vec2 id; varying vec3 n;",
          "void main(){",
          "  if (idMode > 0.5) { gl_FragColor = vec4(id / 255.0, 0.0, 1.0); return; }",
          "  vec3 m = normalize(n);",
          "  float light = 0.42 + 0.5 * max(0.0, dot(m, keyDir)) + 0.16 * max(0.0, dot(m, fillDir));",
          "  gl_FragColor = vec4(floor(min(base * light, vec3(255.0))) / 255.0, 1.0);",
          "}"].join("\n")),
      // render_shot's outline: where the right or lower neighbour is another shape, near-black against
      // the background or the other actor, otherwise darker (both neighbours can apply).
      composite: compile(
        "attribute vec2 pos; varying vec2 uv; void main(){ uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }",
        HP + [
          "uniform sampler2D colorTex, idTex; uniform vec2 texel; varying vec2 uv;",
          "vec2 idAt(vec2 at){ return floor(texture2D(idTex, at).rg * 255.0 + 0.5); }",
          "vec3 edge(vec3 c, vec2 a, vec2 o){",
          "  if (o.x == a.x) return c;",
          "  if (a.x < 0.5 || o.x < 0.5 || a.y != o.y) return vec3(12.0, 12.0, 16.0);",
          "  return floor(c * 0.55);",
          "}",
          "void main(){",
          "  vec3 c = floor(texture2D(colorTex, uv).rgb * 255.0 + 0.5);",
          "  vec2 a = idAt(uv);",
          "  c = edge(c, a, idAt(uv + vec2(texel.x, 0.0)));",
          "  c = edge(c, a, idAt(uv - vec2(0.0, texel.y)));", // the pixel below on screen
          "  gl_FragColor = vec4(c / 255.0, 1.0);",
          "}"].join("\n")),
    };
    quad = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    meshes = { box: boxMesh(), cylinder: cylinderMesh(48) };
  }
  function upload(positions, normals, indices) {
    const vb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, vb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(positions), gl.STATIC_DRAW);
    const nb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, nb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(normals), gl.STATIC_DRAW);
    const ib = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(indices), gl.STATIC_DRAW);
    return { vb, nb, ib, count: indices.length };
  }
  function boxMesh() { // a unit box from -1 to 1, scaled by the part's half size
    const P = [], Nn = [], I = [];
    const faces = [[[1, 0, 0], [0, 1, 0], [0, 0, 1]], [[-1, 0, 0], [0, 1, 0], [0, 0, -1]], [[0, 1, 0], [0, 0, 1], [1, 0, 0]],
      [[0, -1, 0], [0, 0, -1], [1, 0, 0]], [[0, 0, 1], [1, 0, 0], [0, 1, 0]], [[0, 0, -1], [-1, 0, 0], [0, 1, 0]]];
    for (const [n, a, b] of faces) {
      const base = P.length / 3;
      for (const [s, t] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        P.push(n[0] + a[0] * s + b[0] * t, n[1] + a[1] * s + b[1] * t, n[2] + a[2] * s + b[2] * t);
        Nn.push(...n);
      }
      I.push(base, base + 1, base + 2, base, base + 2, base + 3);
    }
    return upload(P, Nn, I);
  }
  function cylinderMesh(k) { // radius 1 and half height 1 along Y, as render_shot's R6 head
    const P = [], Nn = [], I = [];
    for (let i = 0; i <= k; i++) {
      const a = (i / k) * Math.PI * 2, x = Math.cos(a), z = Math.sin(a);
      P.push(x, -1, z, x, 1, z); Nn.push(x, 0, z, x, 0, z);
    }
    for (let i = 0; i < k; i++) { const o = i * 2; I.push(o, o + 2, o + 1, o + 1, o + 2, o + 3); }
    for (const y of [-1, 1]) {
      const centre = P.length / 3;
      P.push(0, y, 0); Nn.push(0, y, 0);
      for (let i = 0; i <= k; i++) { const a = (i / k) * Math.PI * 2; P.push(Math.cos(a), y, Math.sin(a)); Nn.push(0, y, 0); }
      for (let i = 0; i < k; i++) I.push(centre, centre + 1 + i, centre + 2 + i);
    }
    return upload(P, Nn, I);
  }
  let targets = null;
  function target(w, h) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    const depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_STENCIL, w, h); // 24-bit depth
    const fb = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_STENCIL_ATTACHMENT, gl.RENDERBUFFER, depth);
    return { fb, tex, depth, w, h };
  }
  function ensureTargets(w, h) {
    if (targets && targets.w === w && targets.h === h) return;
    if (targets) for (const t of [targets.color, targets.id]) { gl.deleteFramebuffer(t.fb); gl.deleteTexture(t.tex); gl.deleteRenderbuffer(t.depth); }
    targets = { w, h, color: target(w, h), id: target(w, h) };
  }
  function viewProjection(cam, w, h, near, far) {
    const m = cam.m, p = cam.p; // world -> view is the inverse of the camera frame
    const rx = [m[0], m[1], m[2]], uy = [m[3], m[4], m[5]], bz = [m[6], m[7], m[8]];
    const view = [rx[0], uy[0], bz[0], 0, rx[1], uy[1], bz[1], 0, rx[2], uy[2], bz[2], 0,
      -v3.dot(rx, p), -v3.dot(uy, p), -v3.dot(bz, p), 1];
    const f = 1 / Math.tan((cam.fov * Math.PI / 180) / 2), aspect = w / h;
    const proj = [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0];
    const out = new Array(16).fill(0);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) out[c * 4 + r] += proj[k * 4 + r] * view[c * 4 + k];
    return out;
  }
  function bindQuad(prog) {
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.enableVertexAttribArray(prog.a.pos);
    gl.vertexAttribPointer(prog.a.pos, 2, gl.FLOAT, false, 0, 0);
  }
  let lastCamera = null;
  function render(size) {
    if (!gl) { lastCamera = currentCamera(); return; }
    if (!progs) initGL();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = size ? size[0] : Math.max(2, Math.round(canvas.clientWidth * dpr));
    const h = size ? size[1] : Math.max(2, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    ensureTargets(w, h);
    const cam = currentCamera();
    const look = [-cam.m[6], -cam.m[7], -cam.m[8]], up = [cam.m[3], cam.m[4], cam.m[5]], right = [cam.m[0], cam.m[1], cam.m[2]];
    const keyDir = v3.norm(v3.add(v3.add(v3.scale(look, -0.45), v3.scale(up, 0.8)), v3.scale(right, -0.4)));
    const fillDir = v3.norm(v3.add(v3.scale(look, -1), v3.scale(right, 0.6)));
    // near and far fit the actors, so the depth buffer keeps a hand a tenth of a stud into a head in order
    let nearest = Infinity, farthest = 0;
    const parts = [];
    ACTORS.forEach((a, ai) => a.parts.forEach((part, pi) => {
      const t = partAt(ai, pi, state.k), radius = v3.len(part.half);
      const z = v3.dot(v3.sub(t.p, cam.p), look);
      nearest = Math.min(nearest, z - radius); farthest = Math.max(farthest, z + radius);
      parts.push({ ai, part, t });
    }));
    const near = clamp(nearest * 0.5, 0.02, 50), far = Math.max(farthest * 1.25 + 1, near * 4);
    const vp = viewProjection(cam, w, h, near, far);
    const tanY = Math.tan((cam.fov * Math.PI / 180) / 2);
    for (const pass of ["color", "id"]) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, targets[pass].fb);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (pass === "color") {
        const bg = progs.background;
        gl.disable(gl.DEPTH_TEST);
        gl.useProgram(bg.p); bindQuad(bg);
        gl.uniform3fv(bg.u.eye, cam.p); gl.uniform3fv(bg.u.look, look); gl.uniform3fv(bg.u.right, right); gl.uniform3fv(bg.u.up, up);
        gl.uniform2f(bg.u.tanXY, tanY * w / h, tanY); gl.uniform2f(bg.u.size, w, h); gl.uniform1f(bg.u.floorY, D.floor_y);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      }
      gl.enable(gl.DEPTH_TEST);
      const prog = progs.body;
      gl.useProgram(prog.p);
      gl.uniformMatrix4fv(prog.u.vp, false, vp);
      gl.uniform3fv(prog.u.keyDir, keyDir); gl.uniform3fv(prog.u.fillDir, fillDir);
      gl.uniform1f(prog.u.idMode, pass === "id" ? 1 : 0);
      parts.forEach(({ ai, part, t }, index) => {
        const mesh = meshes[part.shape];
        gl.bindBuffer(gl.ARRAY_BUFFER, mesh.vb); gl.enableVertexAttribArray(prog.a.pos); gl.vertexAttribPointer(prog.a.pos, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, mesh.nb); gl.enableVertexAttribArray(prog.a.normal); gl.vertexAttribPointer(prog.a.normal, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, mesh.ib);
        gl.uniformMatrix3fv(prog.u.rot, false, quatMat(t.q));
        gl.uniform3fv(prog.u.halfSize, part.half); gl.uniform3fv(prog.u.at, t.p);
        gl.uniform3fv(prog.u.base, ACTORS[ai].color.map((c) => Math.min(255, c * part.shade)));
        gl.uniform2f(prog.u.id, index + 1, ai + 1);
        gl.drawElements(gl.TRIANGLES, mesh.count, gl.UNSIGNED_SHORT, 0);
      });
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, w, h);
    gl.disable(gl.DEPTH_TEST);
    const c = progs.composite;
    gl.useProgram(c.p); bindQuad(c);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, targets.color.tex); gl.uniform1i(c.u.colorTex, 0);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, targets.id.tex); gl.uniform1i(c.u.idTex, 1);
    gl.uniform2f(c.u.texel, 1 / w, 1 / h);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    lastCamera = cam;
  }

  // ---------------------------------------------------------------- the timeline
  const tl = $("timeline"), tctx = tl.getContext("2d"), tip = $("tip");
  const GUTTER = 96;
  const COLORS = {
    text: "#eceef2", muted: "#a0a5b0", faint: "#6b7180", line: "#2f3442", band: "#262a35", band2: "#2c3140",
    flag: "#ff6060", note: "#ffce5c", ok: "#6edc8c", freeze: "#ffce5c", speed: "#5c98ee", speedFill: "#2a3550",
  };
  const actorColor = (ai) => `rgb(${ACTORS[ai].color.join(",")})`;
  const toAxis = (r) => (state.axis === "real" ? r : story(r));
  const fromAxis = (v) => (state.axis === "real" ? v : real(v));
  const axisStart = () => toAxis(R0);
  const axisEnd = () => toAxis(RLAST);
  function resetView() { state.view = { v0: axisStart(), v1: Math.max(axisEnd(), axisStart() + 1e-3) }; }
  resetView();
  let regions = [];
  function xOf(v, w) { return GUTTER + ((v - state.view.v0) / (state.view.v1 - state.view.v0)) * (w - GUTTER - 10); }
  function vOf(x, w) { return state.view.v0 + ((x - GUTTER) / (w - GUTTER - 10)) * (state.view.v1 - state.view.v0); }
  // Findings belong to the camera they were measured through: the game camera's, a shot camera's inside
  // its shot (it is the game camera there), each saved camera's. The orbit has none of its own.
  function checksFor(id) {
    if (id === "game") return CAM ? { list: D.flags || [], label: "game camera" } : null;
    if (id.startsWith("shot:")) {
      const shot = CAM && (D.shots || []).find((x) => x.name === id.slice(5));
      return shot ? { list: D.flags || [], label: `game camera, inside shot ${shot.name}`, span: [shot.r0, shot.r1] } : null;
    }
    if (id.startsWith("saved:")) {
      const list = (D.camera_flags || {})[id.slice(6)];
      return list ? { list, label: `saved camera ${id.slice(6)}` } : null;
    }
    return null;
  }
  const measuredAt = (checks, r) => !!checks && (!checks.span || (checks.span[0] - 1e-9 <= r && r <= checks.span[1] + 1e-9));
  // a finding's r1 is the end of its last frame, so a frame at r1 is past it
  const flagsAt = (checks, r) => (measuredAt(checks, r) ? checks.list.filter((f) => f.r0 - 1e-9 <= r && r < f.r1 - 1e-9) : []);
  // lanes so overlapping spans stack; the row is as tall as the camera with the most lanes needs
  const laneCache = new Map();
  function lanesOf(list) {
    if (!laneCache.has(list)) {
      const lane = new Map(), ends = [];
      for (const f of list) {
        let i = ends.findIndex((e) => e < f.r0 - 0.02);
        if (i < 0) { i = ends.length; ends.push(0); }
        ends[i] = f.r1;
        lane.set(f, i);
      }
      laneCache.set(list, { lane, count: Math.max(1, ends.length) });
    }
    return laneCache.get(list);
  }
  const FLAG_LANES = Math.max(1, ...[D.flags || [], ...Object.values(D.camera_flags || {})].map((l) => lanesOf(l).count));
  function drawTimeline() {
    const dpr = window.devicePixelRatio || 1;
    const rows = [["ruler", 22], ["clock", 40], ["beats", 34], ["shots", 18]];
    ACTORS.forEach((a, ai) => rows.push(["actor:" + ai, 30], ["markers:" + ai, 16]));
    rows.push(["flags", Math.max(34, 10 + 12 * FLAG_LANES)]);
    const h = rows.reduce((s, r) => s + r[1], 0) + 6;
    tl.style.height = h + "px";
    const w = tl.clientWidth;
    if (tl.width !== Math.round(w * dpr) || tl.height !== Math.round(h * dpr)) { tl.width = Math.round(w * dpr); tl.height = Math.round(h * dpr); }
    const g = tctx;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    g.font = "11px system-ui, 'Segoe UI', sans-serif";
    g.textBaseline = "middle";
    regions = [];
    const span = (a, b) => [xOf(toAxis(a), w), xOf(toAxis(b), w)];
    const spanStory = (a, b) => [xOf(state.axis === "real" ? real(a) : a, w), xOf(state.axis === "real" ? real(b) : b, w)];
    let y = 2;
    const row = {};
    for (const [name, rh] of rows) { row[name] = [y, rh]; y += rh; }
    const label = (name, text, color) => { const [ry, rh] = row[name]; g.fillStyle = color || COLORS.muted; g.fillText(text, 8, ry + rh / 2); };
    label("ruler", state.axis === "real" ? "real time (s)" : "story time (s)");
    label("clock", "clock speed");
    label("beats", "beats");
    label("shots", "shots");
    ACTORS.forEach((a, ai) => { label("actor:" + ai, a.name, actorColor(ai)); label("markers:" + ai, "markers"); });
    {
      const [ry] = row.flags, checks = checksFor(state.camera);
      g.fillStyle = COLORS.muted; g.fillText("flags", 8, ry + 10);
      g.fillStyle = COLORS.faint;
      g.fillText(!checks ? "none (orbit)" : state.camera === "game" ? "game camera" : state.camera.startsWith("shot:") ? "in its shot" : "saved camera", 8, ry + 23);
    }
    g.strokeStyle = COLORS.line; g.lineWidth = 1;
    for (const name of Object.keys(row)) { const [ry] = row[name]; g.beginPath(); g.moveTo(0, ry + 0.5); g.lineTo(w, ry + 0.5); g.stroke(); }
    g.save();
    g.beginPath(); g.rect(GUTTER - 2, 0, w - GUTTER, h); g.clip();
    // a label goes in the first lane with room, or is left to the tooltip
    const placer = (lanes) => { const ends = new Array(lanes).fill(-Infinity); return (x, width) => {
      const lane = ends.findIndex((e) => x >= e + 6);
      if (lane >= 0) ends[lane] = x + width;
      return lane;
    }; };
    // ruler
    {
      const [ry, rh] = row.ruler, range = state.view.v1 - state.view.v0;
      const step = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5].find((s) => range / s <= (w - GUTTER) / 60) || 10;
      g.fillStyle = COLORS.muted; g.strokeStyle = COLORS.line;
      for (let v = Math.ceil(state.view.v0 / step) * step; v <= state.view.v1 + 1e-9; v += step) {
        const x = xOf(v, w);
        g.beginPath(); g.moveTo(x + 0.5, ry + rh - 6); g.lineTo(x + 0.5, ry + rh); g.stroke();
        g.fillText(v.toFixed(step < 0.1 ? 2 : step < 1 ? 1 : 0), x + 3, ry + rh / 2 - 1);
      }
    }
    // the clock: story speed under each pixel (full height = 1x), freezes as amber bars, window names
    {
      const [ry, rh] = row.clock;
      const yOf = (x) => ry + rh - 2 - (rh - 14) * clamp(speedAfter(fromAxis(vOf(x, w))), 0, 1);
      g.fillStyle = COLORS.speedFill;
      g.beginPath(); g.moveTo(GUTTER, ry + rh);
      for (let x = GUTTER; x <= w - 10; x += 1) g.lineTo(x, yOf(x));
      g.lineTo(w - 10, ry + rh); g.closePath(); g.fill();
      g.strokeStyle = COLORS.speed; g.beginPath();
      for (let x = GUTTER; x <= w - 10; x += 1) { if (x === GUTTER) g.moveTo(x, yOf(x)); else g.lineTo(x, yOf(x)); }
      g.stroke();
      const place = placer(1);
      for (const wt of WINDOWS) {
        const [x0, x1] = span(wt.rStart, wt.rEnd);
        const [f0, f1] = span(wt.rAt, wt.rHold);
        const freeze = wt.rHold - wt.rAt;
        if (freeze > 1e-6) { g.fillStyle = COLORS.freeze; g.fillRect(f0, ry + rh - 4, Math.max(2, f1 - f0), 4); }
        const at = Math.max(GUTTER, x0) + 2, tw = g.measureText(wt.name).width;
        if (x1 >= GUTTER && x0 <= w - 10 && place(at, tw) >= 0) { g.fillStyle = COLORS.text; g.fillText(wt.name, at, ry + 7); }
        const phases = `ramp in ${(wt.rAt - wt.rStart).toFixed(3)} s · freeze ${freeze.toFixed(3)} s · hold ${(wt.rHoldEnd - wt.rHold).toFixed(3)} s · ramp out ${(wt.rEnd - wt.rHoldEnd).toFixed(3)} s`;
        regions.push({ x0: Math.min(x0, f0) - 2, x1: Math.max(x1, f1, x0 + 12) + 2, y0: ry, y1: ry + rh,
          html: `<b>window ${esc(wt.name)}</b> <span class="t">real ${wt.rStart.toFixed(3)}–${wt.rEnd.toFixed(3)} · story ${wt.sAt.toFixed(3)}–${wt.sEnd.toFixed(3)}</span><br>${phases}` });
      }
    }
    // beats
    {
      const [ry, rh] = row.beats;
      const place = placer(2);
      for (const [name, s] of Object.entries(D.clock.beats).sort((a, b) => a[1] - b[1])) {
        const x = spanStory(s, s)[0], tw = g.measureText(name).width;
        g.strokeStyle = "#8c93a3"; g.beginPath(); g.moveTo(x + 0.5, ry + 2); g.lineTo(x + 0.5, ry + rh - 2); g.stroke();
        const lane = place(x + 3, tw);
        if (lane >= 0) { g.fillStyle = COLORS.text; g.fillText(name, x + 3, ry + 9 + lane * 14); }
        regions.push({ x0: x - 4, x1: x + 4 + (lane >= 0 ? tw : 0), y0: ry, y1: ry + rh,
          html: `<b>beat ${esc(name)}</b> <span class="t">story ${s.toFixed(4)} · real ${real(s).toFixed(4)}</span>` });
      }
    }
    // shots
    if (D.shots) {
      const [ry, rh] = row.shots;
      D.shots.forEach((shot, k) => {
        const end = k + 1 < D.shots.length ? D.shots[k + 1].r0 : shot.r1;
        const [x0, x1] = span(shot.r0, end);
        g.fillStyle = k % 2 ? COLORS.band : COLORS.band2;
        g.fillRect(x0, ry + 2, Math.max(1, x1 - x0), rh - 4);
        const v0 = Math.max(x0, GUTTER), v1 = Math.min(x1, w - 10);
        if (v1 - v0 > g.measureText(shot.name).width + 6) { g.fillStyle = COLORS.muted; g.fillText(shot.name, v0 + 3, ry + rh / 2); }
        regions.push({ x0, x1, y0: ry, y1: ry + rh, html: `<b>shot ${esc(shot.name)}</b> <span class="t">real ${shot.r0.toFixed(3)}–${end.toFixed(3)}</span>` });
      });
    }
    // actors: clips (then holding the last frame), pinned spans and seams; markers
    ACTORS.forEach((a, ai) => {
      const [ry, rh] = row["actor:" + ai];
      a.clips.forEach((clip, k) => {
        const next = a.clips[k + 1];
        const until = next ? next.start : Math.max(clip.start + clip.length, SEND);
        const [x0, xe] = spanStory(clip.start, clip.start + clip.length);
        const [, x1] = spanStory(clip.start, until);
        g.fillStyle = actorColor(ai); g.globalAlpha = 0.85;
        g.fillRect(x0, ry + 5, Math.max(1, xe - x0), rh - 14);
        g.globalAlpha = 0.25; g.fillRect(xe, ry + 5, Math.max(0, x1 - xe), rh - 14);
        g.globalAlpha = 1;
        const v0 = Math.max(x0, GUTTER), v1 = Math.min(xe, w - 10);
        if (v1 - v0 > g.measureText(clip.name).width + 8) { g.fillStyle = "#111"; g.fillText(clip.name, v0 + 4, ry + 5 + (rh - 14) / 2); }
        regions.push({ x0, x1, y0: ry, y1: ry + rh - 8,
          html: `<b>${esc(a.name)}: ${esc(clip.name)}</b> r${clip.revision} <span class="t">story ${clip.start.toFixed(3)}–${(clip.start + clip.length).toFixed(3)}${until > clip.start + clip.length + 1e-6 ? ", then holds its last frame to " + until.toFixed(3) : ""}</span>` });
      });
      for (const pin of a.pinned || []) {
        const [x0, x1] = span(pin.r0, pin.r1);
        g.fillStyle = COLORS.note; g.fillRect(x0, ry + rh - 7, Math.max(1, x1 - x0), 3);
        regions.push({ x0, x1, y0: ry + rh - 9, y1: ry + rh,
          html: `<b>${esc(a.name)} held by pin ${esc(pin.pin)}</b> <span class="t">real ${pin.r0.toFixed(3)}–${pin.r1.toFixed(3)}</span>` });
      }
      for (const seam of (D.seams || []).filter((s) => s.actor === a.name)) {
        const x = span(seam.r, seam.r)[0], bad = seam.flags.length > 0;
        g.fillStyle = bad ? COLORS.flag : seam.kind === "cut" ? COLORS.muted : COLORS.ok;
        g.beginPath(); g.moveTo(x, ry + 2); g.lineTo(x + 5, ry + 9); g.lineTo(x - 5, ry + 9); g.closePath(); g.fill();
        regions.push({ x0: x - 6, x1: x + 6, y0: ry, y1: ry + 12,
          html: `<b>seam ${esc(seam.seam)}</b> (${esc(seam.kind)}) <span class="t">real ${seam.r.toFixed(3)}</span><br>${[...seam.flags.map((f) => `<span class="flag">${esc(f)}</span>`), ...seam.notes.map(esc)].join("<br>") || "continuous"}` });
      }
      const [my, mh] = row["markers:" + ai];
      for (const m of (D.markers || []).filter((m) => m.actor === a.name)) {
        const x = span(m.r, m.r)[0];
        g.fillStyle = actorColor(ai);
        g.beginPath(); g.moveTo(x, my + 2); g.lineTo(x + 4, my + mh / 2); g.lineTo(x, my + mh - 2); g.lineTo(x - 4, my + mh / 2); g.closePath(); g.fill();
        regions.push({ x0: x - 5, x1: x + 5, y0: my, y1: my + mh,
          html: `<b>${esc(m.name)}</b>${m.value ? " = " + esc(m.value) : ""} <span class="t">${esc(m.clip)} · story ${m.s.toFixed(4)} · real ${m.r.toFixed(4)}</span>` });
      }
    });
    // flags and notes in lanes: the camera on screen's (the orbit shows the game camera's, dimmed)
    {
      const [ry, rh] = row.flags;
      const checks = checksFor(state.camera);
      const list = checks ? checks.list : (D.flags || []);
      const { lane } = lanesOf(list);
      const source = checks ? checks.label : "game camera (the orbit has no findings of its own)";
      for (const f of list) {
        const [x0, x1] = span(f.r0, f.r1);
        const yy = ry + 5 + 12 * lane.get(f);
        const outside = !checks || (checks.span && (f.r1 <= checks.span[0] || f.r0 > checks.span[1] + 1e-9));
        g.fillStyle = f.kind === "flag" ? COLORS.flag : COLORS.note;
        g.globalAlpha = (f.kind === "flag" ? 0.9 : 0.6) * (outside ? 0.3 : 1);
        g.fillRect(x0, yy, Math.max(2, x1 - x0), 8);
        g.globalAlpha = 1;
        regions.push({ x0, x1: Math.max(x1, x0 + 3), y0: yy - 2, y1: yy + 10,
          html: `<b class="${f.kind}">${f.kind} ${esc(f.key)}</b> <span class="t">real ${f.r0.toFixed(3)}–${f.r1.toFixed(3)} · ${esc(source)}</span><br>${esc(f.message)}` });
      }
      if (checks && checks.span) { // a shot camera is measured inside its shot only
        const [a0, a1] = span(checks.span[0], checks.span[1]);
        g.fillStyle = "#0d0f1499";
        g.fillRect(GUTTER - 2, ry + 1, Math.max(0, a0 - GUTTER + 2), rh - 1);
        g.fillRect(a1, ry + 1, Math.max(0, w - a1), rh - 1);
      }
    }
    // the loop span and the playhead
    if (state.loop) {
      const [l0, l1] = loopSpan();
      const [x0, x1] = span(l0, l1);
      g.fillStyle = "#ffffff12"; g.fillRect(x0, 0, x1 - x0, h);
    }
    const px = xOf(toAxis(now()), w);
    g.strokeStyle = "#ffffff"; g.lineWidth = 1.5;
    g.beginPath(); g.moveTo(px, 0); g.lineTo(px, h); g.stroke();
    g.restore();
  }

  // ---------------------------------------------------------------- readouts
  function phaseAt(r) {
    const w = windowAt(r);
    if (!w) return "";
    const ph = r < w.rAt ? "ramp in" : r < w.rHold ? "freeze" : r < w.rHoldEnd ? "hold" : "ramp out";
    return `${w.name} · ${ph}`;
  }
  function updateReadouts() {
    const k = state.k, r = now(), s = story(r), sp = speedAfter(r);
    $("clock-r").textContent = r.toFixed(3);
    $("clock-s").textContent = s.toFixed(4);
    $("clock-frame").textContent = `${k} / ${N - 1}`;
    const speed = $("clock-speed");
    speed.textContent = sp < 1e-6 ? "frozen" : sp.toFixed(sp < 0.1 ? 3 : 2) + "×";
    speed.parentElement.classList.toggle("full", Math.abs(sp - 1) < 1e-6);
    $("clock-phase").textContent = phaseAt(r);
    const cam = lastCamera;
    const checks = checksFor(state.camera), measured = measuredAt(checks, r);
    const active = flagsAt(checks, r);
    const why = !checks ? "checks: measured through the game camera and saved cameras"
      : "checks: this shot's camera is measured inside its shot";
    $("hud-top").innerHTML = [
      `f ${k}  r ${r.toFixed(3)}  s ${s.toFixed(4)}  ${sp < 1e-6 ? "frozen" : sp.toFixed(3) + "×"}` +
        (cam ? `  ${esc(cam.shot)}${state.camera.startsWith("shot:") ? " (shot camera)" : ""}  fov ${cam.fov.toFixed(1)}` : ""),
      ...(measured ? active.slice(0, 3).map((f) => `<span class="${f.kind}">${f.kind.toUpperCase()} ${esc(f.message)}</span>`)
        : [`<span class="muted">${why}</span>`]),
      ...(active.length > 3 ? [`<span class="muted">+${active.length - 3} more below</span>`] : []),
    ].join("<br>");
    $("hud-bottom").innerHTML = ACTORS.map((a) => {
      const [ci, frame] = a.owner[k];
      const pin = (a.pinned || []).find((p) => p.r0 - 1e-9 <= r && r <= p.r1 + 1e-9);
      return `${esc(a.name)}: ${esc(a.clips[ci].name)} f${frame.toFixed(1)}` + (pin ? ` <span class="held">held by ${esc(pin.pin)}</span>` : "");
    }).join("   ");
    const near = (list) => list.filter((m) => Math.abs(m.r - r) < 0.25).sort((a, b) => Math.abs(a.r - r) - Math.abs(b.r - r));
    const li = (t, body, cls) => `<li><span class="t">${t}</span><span class="${cls || ""}">${body}</span></li>`;
    const swatch = (name) => `<span class="swatch" style="background:${actorColor(ACTORS.findIndex((a) => a.name === name))}"></span>`;
    $("details").innerHTML = [
      `<div class="card"><h2>Flags on this frame</h2><p class="source">${esc(checks ? checks.label : "free orbit: not measured")}</p><ul>${
        !measured ? `<li class="none">not measured through this camera${checks ? " outside its shot" : ""}</li>`
          : active.length ? active.map((f) => li(f.r0.toFixed(2), `${esc(f.key)}: ${esc(f.message)}`, f.kind)).join("") : '<li class="none">none</li>'}</ul></div>`,
      `<div class="card"><h2>Markers and seams within 0.25 s</h2><ul>${[
        ...near(D.markers || []).slice(0, 6).map((m) => li(m.r.toFixed(3), `${swatch(m.actor)} ${esc(m.name)} <span class="muted">${esc(m.clip)}</span>`)),
        ...near(D.seams || []).map((x) => li(x.r.toFixed(3), `${swatch(x.actor)} seam ${esc(x.seam)} (${x.kind})${x.flags.length ? ": " + esc(x.flags.join("; ")) : ""}`, x.flags.length ? "flag" : "")),
      ].join("") || '<li class="none">none</li>'}</ul></div>`,
      `<div class="card"><h2>Clips</h2><ul>${ACTORS.map((a) => { const [ci, frame] = a.owner[k]; const c = a.clips[ci];
        return li("", `${swatch(a.name)} ${esc(a.name)}: ${esc(c.name)} r${c.revision}, frame ${frame.toFixed(2)}`); }).join("")}</ul></div>`,
    ].join("");
  }

  // ---------------------------------------------------------------- control
  let dirty = true, fitted = false;
  // The stage takes the height the header, transport and timeline leave, so all of them fit on screen.
  function fitStage() {
    const reserved = document.querySelector(".bar").offsetHeight + document.querySelector(".transport").offsetHeight + tl.offsetHeight + 60;
    document.documentElement.style.setProperty("--reserved", reserved + "px");
  }
  function setFrame(k) {
    const next = clamp(Math.round(k), 0, N - 1);
    state.clock = timeOf(next);
    if (next !== state.k) { state.k = next; }
    dirty = true;
  }
  const setTime = (r) => setFrame(nearestFrame(r));
  function frame() {
    if (!dirty) return;
    render(); drawTimeline(); updateReadouts(); dirty = false;
    if (!fitted) { fitted = true; fitStage(); dirty = true; } // the canvas size changes with it
  }
  // Loop: the slow-motion window at the playhead (to within half a frame), else the whole scene.
  function loopSpan() {
    const r = state.clock, half = 0.5 / RATE;
    const w = WINDOWS.find((x) => x.rStart - half <= r && r <= x.rEnd + half && x.rEnd > x.rStart);
    return w ? [w.rStart, w.rEnd] : [R0, RLAST];
  }
  let lastTick = null, loopRange = null;
  // Playing moves a real-time clock by the wall time passed, times the rate; the frame on screen is the
  // last one whose time the clock has reached.
  function advance(seconds) {
    if (!state.playing) return;
    let clock = state.clock + seconds * state.rate;
    if (state.loop && loopRange) { // once the last frame has had its time, round again from the first
      const first = firstFrameFrom(loopRange[0]);
      const last = clamp(Math.floor((loopRange[1] - R0) * RATE + 1e-6), first, N - 1);
      const start = timeOf(first), end = timeOf(last) + 1 / RATE;
      if (clock >= end - 1e-9) clock = start + ((clock - end) % (end - start));
    } else if (clock >= RLAST) { clock = RLAST; play(false); }
    state.clock = clock;
    const k = clamp(Math.floor((clock - R0) * RATE + 1e-6), 0, N - 1);
    if (k !== state.k) { state.k = k; dirty = true; }
  }
  function showError(e) {
    console.error(e);
    $("error").hidden = false;
    $("error").textContent = "The viewer hit an error: " + ((e && e.message) || e);
  }
  function tick(t) {
    try {
      if (state.playing && lastTick !== null) advance((t - lastTick) / 1000);
      lastTick = state.playing ? t : null;
      frame();
    } catch (e) { dirty = false; showError(e); } // shown once; the next change draws again
    requestAnimationFrame(tick);
  }
  function play(on) {
    state.playing = on === undefined ? !state.playing : on;
    if (state.playing) {
      if (state.k >= N - 1) setFrame(0);
      state.clock = now();
      loopRange = loopSpan();
    }
    document.body.classList.toggle("playing", state.playing);
    $("play").setAttribute("aria-label", state.playing ? "Pause" : "Play");
  }
  function step(n) { play(false); setFrame(state.k + n); }
  function stepStory(dir) { // one story frame (1/60 s of story): many real frames in slow motion
    play(false);
    const x = (real(story(now()) + dir / 60) - R0) * RATE;
    let k = dir > 0 ? Math.ceil(x - 1e-6) : Math.floor(x + 1e-6);
    if (dir > 0 && k <= state.k) k = state.k + 1;
    if (dir < 0 && k >= state.k) k = state.k - 1;
    setFrame(k);
  }
  function jump(dir) { // the previous or next beat or marker
    const frames = [...new Set([...Object.values(D.clock.beats).map(real), ...(D.markers || []).map((m) => m.r)].map(firstFrameFrom))].sort((a, b) => a - b);
    const next = dir > 0 ? frames.find((f) => f > state.k) : frames.reverse().find((f) => f < state.k);
    if (next !== undefined) { play(false); setFrame(next); }
  }
  function setAxis(axis) {
    if (axis !== "real" && axis !== "story") return;
    const keep = [fromAxis(state.view.v0), fromAxis(state.view.v1)];
    state.axis = axis;
    state.view = { v0: toAxis(keep[0]), v1: toAxis(keep[1]) };
    if (state.view.v1 - state.view.v0 < 1e-3) resetView();
    document.querySelectorAll("[data-axis]").forEach((b) => b.classList.toggle("on", b.dataset.axis === axis));
    dirty = true;
  }
  function setRate(rate) {
    state.rate = rate;
    document.querySelectorAll("[data-rate]").forEach((b) => b.classList.toggle("on", Number(b.dataset.rate) === rate));
  }
  function setLoop(on) {
    state.loop = on;
    $("loop").checked = on;
    loopRange = loopSpan();
    dirty = true;
  }
  function setCamera(id) {
    if (!cameras.some((c) => c.id === id)) return;
    if (id === "orbit" && state.camera !== "orbit") { // start the orbit where the current camera is
      const cam = currentCamera(), look = [-cam.m[6], -cam.m[7], -cam.m[8]];
      const c = actorsCentre(), dist = Math.max(4, v3.dot(v3.sub(c, cam.p), look));
      const to = v3.norm(v3.sub(cam.p, c));
      state.orbit = { target: c, dist, yaw: Math.atan2(to[0], to[2]), pitch: Math.asin(clamp(to[1], -0.99, 0.99)) };
    }
    state.camera = id;
    $("camera").value = id;
    $("frame").classList.toggle("orbit", id === "orbit");
    $("hud-hint").hidden = id !== "orbit";
    dirty = true;
  }

  const select = $("camera");
  for (const group of [...new Set(cameras.map((c) => c.group))]) {
    const og = document.createElement("optgroup");
    og.label = group;
    for (const c of cameras.filter((x) => x.group === group)) {
      const o = document.createElement("option"); o.value = c.id; o.textContent = c.label; og.appendChild(o);
    }
    select.appendChild(og);
  }
  select.addEventListener("change", () => { setCamera(select.value); select.blur(); }); // keys go back to the player
  $("orbit-reset").addEventListener("click", () => { if (state.camera !== "orbit") setCamera("orbit"); frameActors(); dirty = true; });
  $("play").addEventListener("click", () => play());
  $("to-start").addEventListener("click", () => { play(false); setFrame(0); });
  $("to-end").addEventListener("click", () => { play(false); setFrame(N - 1); });
  $("step-back").addEventListener("click", (e) => (e.shiftKey ? stepStory(-1) : step(-1)));
  $("step-fwd").addEventListener("click", (e) => (e.shiftKey ? stepStory(1) : step(1)));
  document.querySelectorAll("[data-rate]").forEach((b) => b.addEventListener("click", () => setRate(Number(b.dataset.rate))));
  document.querySelectorAll("[data-axis]").forEach((b) => b.addEventListener("click", () => setAxis(b.dataset.axis)));
  $("loop").addEventListener("change", (e) => setLoop(e.target.checked));

  // timeline: drag to scrub, wheel to zoom, double-click to show everything, hover for details
  let scrubbing = false;
  function scrubTo(e) {
    const rect = tl.getBoundingClientRect(), x = e.clientX - rect.left;
    if (x < GUTTER - 4) return;
    play(false);
    setTime(fromAxis(clamp(vOf(x, rect.width), axisStart(), axisEnd())));
  }
  tl.addEventListener("pointerdown", (e) => { scrubbing = true; tl.setPointerCapture(e.pointerId); scrubTo(e); });
  tl.addEventListener("pointermove", (e) => {
    if (scrubbing) { scrubTo(e); tip.hidden = true; return; }
    const rect = tl.getBoundingClientRect(), x = e.clientX - rect.left, y = e.clientY - rect.top;
    const hit = [...regions].reverse().find((g) => x >= g.x0 && x <= g.x1 && y >= g.y0 && y <= g.y1);
    if (!hit) { tip.hidden = true; return; }
    tip.innerHTML = hit.html;
    tip.hidden = false;
    tip.style.left = clamp(x + 12, 4, rect.width - tip.offsetWidth - 4) + "px";
    tip.style.top = (y + 14) + "px";
  });
  tl.addEventListener("pointerup", () => { scrubbing = false; });
  tl.addEventListener("pointercancel", () => { scrubbing = false; });
  tl.addEventListener("pointerleave", () => { tip.hidden = true; });
  tl.addEventListener("wheel", (e) => {
    e.preventDefault();
    const rect = tl.getBoundingClientRect(), x = e.clientX - rect.left;
    const at = vOf(x, rect.width), k = Math.exp(e.deltaY * 0.0015);
    let v0 = at - (at - state.view.v0) * k, v1 = at + (state.view.v1 - at) * k;
    const lo = axisStart(), hi = axisEnd();
    if (v1 - v0 > hi - lo) { v0 = lo; v1 = hi; }
    if (v1 - v0 < 4 / RATE) return; // a few frames across is as close as it goes
    if (v0 < lo) { v1 += lo - v0; v0 = lo; }
    if (v1 > hi) { v0 -= v1 - hi; v1 = hi; }
    state.view = { v0, v1 }; dirty = true;
  }, { passive: false });
  tl.addEventListener("dblclick", () => { resetView(); dirty = true; });

  // orbit: drag to turn, right-drag or Shift-drag to pan, wheel to zoom
  let drag = null;
  canvas.addEventListener("contextmenu", (e) => { if (state.camera === "orbit") e.preventDefault(); });
  canvas.addEventListener("pointerdown", (e) => {
    if (state.camera !== "orbit") return;
    drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey };
    canvas.setPointerCapture(e.pointerId);
    $("frame").classList.add("dragging");
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    drag.x = e.clientX; drag.y = e.clientY;
    const o = state.orbit;
    if (drag.pan) {
      const cam = currentCamera(), k = o.dist * 0.0018;
      o.target = v3.add(o.target, v3.add(v3.scale([cam.m[0], cam.m[1], cam.m[2]], -dx * k), v3.scale([cam.m[3], cam.m[4], cam.m[5]], dy * k)));
    } else {
      o.yaw -= dx * 0.008; o.pitch = clamp(o.pitch + dy * 0.008, -1.45, 1.45);
    }
    dirty = true;
  });
  const endDrag = () => { drag = null; $("frame").classList.remove("dragging"); };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("wheel", (e) => {
    if (state.camera !== "orbit") return;
    e.preventDefault();
    state.orbit.dist = clamp(state.orbit.dist * Math.exp(e.deltaY * 0.0012), 1, 5000); dirty = true;
  }, { passive: false });

  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target && (e.target.tagName === "SELECT" || e.target.tagName === "INPUT")) return;
    const k = e.key;
    if (k === " ") { e.preventDefault(); play(); }
    else if (k === "ArrowLeft") { e.preventDefault(); e.shiftKey ? stepStory(-1) : step(-1); }
    else if (k === "ArrowRight") { e.preventDefault(); e.shiftKey ? stepStory(1) : step(1); }
    else if (k === "Home") { e.preventDefault(); play(false); setFrame(0); }
    else if (k === "End") { e.preventDefault(); play(false); setFrame(N - 1); }
    else if (k === "[") jump(-1);
    else if (k === "]") jump(1);
    else if (k === "a" || k === "A") setAxis(state.axis === "real" ? "story" : "real");
    else if (k === "c" || k === "C") { const i = cameras.findIndex((c) => c.id === state.camera); setCamera(cameras[(i + 1) % cameras.length].id); }
    else if (k === "o" || k === "O") setCamera("orbit");
    else if (k === "f" || k === "F") { if (state.camera !== "orbit") setCamera("orbit"); frameActors(); dirty = true; }
    else if (k === "l" || k === "L") setLoop(!state.loop);
    else if (k === "h" || k === "H") $("frame").classList.toggle("hud-off");
    else if (k === "1") setRate(1);
    else if (k === "2") setRate(0.5);
    else if (k === "3") setRate(0.25);
  });
  window.addEventListener("resize", () => { fitted = false; dirty = true; });

  // ---------------------------------------------------------------- start
  $("scene-name").textContent = D.name;
  document.title = D.name + " · scene viewer";
  $("scene-source").textContent = `scene ${D.scene_id.slice(0, 8)} r${D.scene_revision} · ` +
    D.revisions.map((p) => `${p.clip} r${p.revision}`).join(" · ");
  const params = new URLSearchParams(location.search);
  const number = (name) => {
    const raw = params.get(name), v = raw === null || raw.trim() === "" ? NaN : Number(raw);
    return Number.isFinite(v) ? v : null;
  };
  if (number("r") !== null) setTime(number("r"));
  else if (number("s") !== null) setTime(real(number("s")));
  else if (params.has("window") && D.clock.windows[params.get("window")]) setFrame(firstFrameFrom(D.clock.windows[params.get("window")].rStart));
  else setFrame(0);
  if (params.has("axis")) setAxis(params.get("axis"));
  if (state.camera === "orbit") frameActors();
  setCamera(params.get("camera") || state.camera);
  requestAnimationFrame(tick);

  // ---------------------------------------------------------------- the checking interface
  window.viewer = {
    ready: true,
    data: D,
    frames: N, rate: RATE,
    story, real, speedAfter, nearestFrame, firstFrameFrom, timeOf,
    setTime(r) { play(false); setTime(r); frame(); return this.state(); },
    setFrame(k) { play(false); setFrame(k); frame(); return this.state(); },
    setCamera(id) { setCamera(id); frame(); return state.camera; },
    setAxis(axis) { setAxis(axis); frame(); },
    play(on) { play(on === undefined ? true : !!on); return this.state(); },
    /** Move playback on by this much wall time, as the animation loop does each display frame. */
    advance(seconds) { advance(seconds); frame(); return this.state(); },
    setRate(rate) { setRate(rate); return state.rate; },
    setLoop(on) { setLoop(!!on); return state.loop; },
    /** The next (1) or previous (-1) beat or marker, as ] and [ do. */
    jump(dir) { jump(dir); frame(); return this.state(); },
    /** Render the current frame at an exact pixel size (render_shot's is 480x270) as a PNG data URL. */
    snapshot(w, h) { render([w, h]); const url = canvas.toDataURL("image/png"); dirty = true; return url; },
    /** Every part centre through the current camera, in pixels of a w x h frame (null behind the lens). */
    project(w, h) {
      const cam = currentCamera(), out = {};
      const tanY = Math.tan((cam.fov * Math.PI / 180) / 2), tanX = tanY * w / h;
      const right = [cam.m[0], cam.m[1], cam.m[2]], up = [cam.m[3], cam.m[4], cam.m[5]], look = [-cam.m[6], -cam.m[7], -cam.m[8]];
      ACTORS.forEach((a, ai) => a.parts.forEach((part, pi) => {
        const d = v3.sub(partAt(ai, pi, state.k).p, cam.p), z = v3.dot(d, look);
        out[a.name + "|" + part.name] = z <= 1e-4 ? null : [(v3.dot(d, right) / z / tanX + 1) * w / 2, (1 - v3.dot(d, up) / z / tanY) * h / 2];
      }));
      return out;
    },
    /** The findings on this frame for the camera on screen, and which camera measured them. */
    checks() {
      const c = checksFor(state.camera);
      return { source: c ? c.label : null, measured: measuredAt(c, now()),
        flags: flagsAt(c, now()).map((f) => ({ kind: f.kind, key: f.key, message: f.message })) };
    },
    /** The timeline's hover texts as drawn (HTML). */
    tooltips() { return regions.map((g) => g.html); },
    state() {
      const cam = currentCamera();
      return { frame: state.k, r: now(), s: story(now()), speed: speedAfter(now()), camera: state.camera, shot: cam.shot, fov: cam.fov,
        playing: state.playing, rate: state.rate, axis: state.axis, loop: state.loop };
    },
  };
})();
