'use strict';

(() => {
  const TAU = Math.PI * 2;
  const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
  const CAMERA = 4;
  const STEPS = 48;
  const SHADES = 12;
  const POINTS = 672;
  const CODES = ['01', '10', '00', '11', '101', '011'];
  const CIRCLE = Array.from({length: STEPS + 1}, (_, i) => {
    const angle = i * TAU / STEPS;
    return [Math.cos(angle), Math.sin(angle)];
  });
  const OCTAHEDRON = [
    [0, -.55, 0], [.42, 0, 0], [0, 0, .42],
    [-.42, 0, 0], [0, 0, -.42], [0, .55, 0],
  ];
  const EDGES = [
    [0, 1], [0, 2], [0, 3], [0, 4], [1, 2], [2, 3],
    [3, 4], [4, 1], [5, 1], [5, 2], [5, 3], [5, 4],
  ];

  const PROFILES = {
    starting:   {radius: .86, light: .63, rotate: .10, disperse: .08},
    standby:    {radius: .98, light: .87, rotate: .12, disperse: 0},
    listening:  {radius: 1.11, light: 1.27, rotate: .20, disperse: .025},
    processing: {radius: .92, light: 1.12, rotate: .80, disperse: 0},
    executing:  {radius: 1.04, light: 1.16, rotate: .33, disperse: .015},
    speaking:   {radius: 1.01, light: 1.16, rotate: .23, disperse: 0},
    error:      {radius: .95, light: .69, rotate: .18, disperse: .06},
    offline:    {radius: .72, light: .25, rotate: .025, disperse: 1},
  };

  function noise(i) {
    const value = Math.sin(i * 127.1 + 311.7) * 43758.5453;
    return value - Math.floor(value);
  }

  // A Fibonacci sphere gives evenly spaced points with a stable silhouette.
  const particles = Array.from({length: POINTS}, (_, i) => {
    const y = 1 - (i + .5) * 2 / POINTS;
    const band = Math.sqrt(1 - y * y);
    const azimuth = i * GOLDEN_ANGLE;
    const depth = noise(i + 3);
    const radius = depth > .84 ? .68 + depth * .23 : .975 + depth * .055;
    return {
      x: Math.cos(azimuth) * band * radius,
      y: y * radius,
      z: Math.sin(azimuth) * band * radius,
      drift: noise(i + 17),
      size: noise(i + 43),
    };
  });

  const colors = Array.from({length: SHADES}, (_, i) => {
    const t = i / (SHADES - 1);
    return `rgba(${Math.round(11 + 148 * t ** 3)},${Math.round(112 + 143 * t)},${Math.round(42 + 132 * t ** 2)},${.21 + .78 * t})`;
  });

  window.NeoCore = function NeoCore(canvas) {
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      return {setState() {}, setEffects() {}, setActive() {}};
    }

    const xs = new Float32Array(POINTS);
    const ys = new Float32Array(POINTS);
    const sizes = new Float32Array(POINTS);
    const shades = new Uint8Array(POINTS);
    let state = 'offline';
    let effects = 'full';
    let active = false;
    let frame = 0;
    let previous = 0;
    let deadline = 0;
    let elapsed = 0;
    let stateAge = 0;
    let lastExecution = -Infinity;
    let angle = .62;
    let radius = PROFILES.offline.radius;
    let light = PROFILES.offline.light;
    let speed = PROFILES.offline.rotate;
    let disperse = PROFILES.offline.disperse;
    let width = 0;
    let height = 0;
    let mx = 0;
    let my = 0;
    let scale = 0;
    let halo = null;
    let cy = 1;
    let sy = 0;
    let ct = 1;
    let st = 0;
    let projX = 0;
    let projY = 0;
    let projZ = 0;

    function project(x, y, z) {
      const px = x * cy + z * sy;
      const pz = z * cy - x * sy;
      const py = y * ct - pz * st;
      projZ = y * st + pz * ct;
      const perspective = CAMERA / (CAMERA - projZ);
      projX = mx + px * scale * perspective;
      projY = my + py * scale * perspective;
    }

    function paintOrbits() {
      const geometryAlpha = light * (1 - disperse * .75);
      ctx.strokeStyle = '#50f992';
      ctx.lineWidth = .65;
      ctx.globalAlpha = geometryAlpha * .22;

      // Three intersecting curves, projected with the same camera as the point cloud.
      for (let ring = 0; ring < 3; ring++) {
        const inclination = .28 + ring * .88;
        const s = Math.sin(inclination);
        const c = Math.cos(inclination);
        const r = 1.19 + ring * .045;
        ctx.beginPath();
        for (let i = 0; i <= STEPS; i++) {
          const [x, y] = CIRCLE[i];
          if (ring === 1) project(x * c * r, x * s * r, y * r);
          else project(x * r, y * c * r, y * s * r);
          if (i) ctx.lineTo(projX, projY);
          else ctx.moveTo(projX, projY);
        }
        ctx.stroke();
      }

      ctx.globalAlpha = geometryAlpha * .12;
      ctx.beginPath();
      for (const [from, to] of EDGES) {
        const [ax, ay, az] = OCTAHEDRON[from];
        const [bx, by, bz] = OCTAHEDRON[to];
        project(ax, ay, az);
        ctx.moveTo(projX, projY);
        project(bx, by, bz);
        ctx.lineTo(projX, projY);
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    function paintParticles() {
      const step = effects === 'full' ? 1 : 2;
      const sizeScale = Math.min(1.25, Math.max(.75, scale / 118));
      const glitch = state === 'error' && effects === 'full' && stateAge < .5 &&
        (stateAge < .10 || (stateAge > .28 && stateAge < .40));

      for (let i = 0; i < POINTS; i += step) {
        const particle = particles[i];
        const spread = disperse * (.18 + particle.drift * .64);
        const pulse = .015 * Math.sin(elapsed * 1.8 + particle.drift * TAU);
        const r = 1 + spread + pulse * Number(effects === 'full');
        project(particle.x * r, particle.y * r, particle.z * r);
        const depth = Math.max(0, Math.min(1, (projZ + 1) * .5));
        const key = Math.max(0, .35 - ((projX - mx) * .34 + (projY - my) * .55) / scale);
        const sparkle = particle.size > .91 ? .22 : 0;
        const strength = (.22 + depth * .65 + key * .18 + sparkle) * light;

        xs[i] = projX + (glitch && particle.y > -.42 && particle.y < .13 ? .085 * scale : 0);
        ys[i] = projY;
        sizes[i] = (.72 + particle.size * 1.55 + depth * .64) * sizeScale;
        shades[i] = Math.min(SHADES - 1, Math.floor(strength * (SHADES - 1)));
      }

      // Batch each shade into a single draw operation.
      for (let shade = 0; shade < SHADES; shade++) {
        ctx.fillStyle = colors[shade];
        ctx.beginPath();
        for (let i = 0; i < POINTS; i += step) {
          if (shades[i] !== shade) continue;
          const size = sizes[i];
          ctx.rect(xs[i] - size * .5, ys[i] - size * .5, size, size);
        }
        ctx.fill();
      }
    }

    function paintCode() {
      if (effects !== 'full' || state === 'offline') return;
      const inward = state === 'processing';
      ctx.font = '9px ui-monospace, monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#a1ffc2';
      ctx.strokeStyle = '#48f58d';

      for (let i = 0; i < 12; i++) {
        const azimuth = i * GOLDEN_ANGLE;
        const lane = (i * .17) % 1;
        const phase = inward ? (1 + lane - (stateAge * .55) % 1) % 1 : lane;
        const r = 1.06 + phase * .53;
        const y = (i % 5 - 2) * .24;
        const x = Math.cos(azimuth);
        const z = Math.sin(azimuth);
        project(x * r, y, z * r);
        if (projZ < -.3) continue;
        ctx.globalAlpha = (inward ? .43 : .35) * Math.min(light, 1);
        ctx.fillText(CODES[i % CODES.length], projX, projY);
        if (inward) {
          const endX = projX;
          const endY = projY;
          project(x * (r + .11), y * 1.05, z * (r + .11));
          ctx.globalAlpha = .26;
          ctx.beginPath();
          ctx.moveTo(endX, endY + 6);
          ctx.lineTo(projX, projY + 6);
          ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;
    }

    function paintPulses() {
      const sinceExecution = elapsed - lastExecution;
      if (effects === 'off' || (state !== 'executing' && sinceExecution >= .8)) return;
      ctx.strokeStyle = '#74ffa7';
      ctx.lineWidth = .8;
      for (let i = 0; i < 2; i++) {
        const phase = (sinceExecution * .85 + i * .5) % 1;
        const r = scale * (.82 + phase * .72);
        const fading = state === 'executing' ? 1 : Math.max(0, 1 - sinceExecution / .8);
        ctx.globalAlpha = (.42 - phase * .42) * fading * (effects === 'full' ? 1 : .65);
        ctx.beginPath();
        ctx.ellipse(mx, my, r, r * .34, -.22, 0, TAU);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }

    function draw(delta = 0, settle = false) {
      if (width <= 0 || height <= 0) return;
      const target = PROFILES[state];
      const blend = settle ? 1 : Math.min(1, delta * 5);
      elapsed += delta;
      stateAge += delta;
      radius += (target.radius - radius) * blend;
      light += (target.light - light) * blend;
      speed += (target.rotate - speed) * blend;
      disperse += (target.disperse - disperse) * blend;
      angle = (angle + speed * delta) % TAU;
      const tilt = .31 + .10 * Math.sin(elapsed * .34);
      cy = Math.cos(angle);
      sy = Math.sin(angle);
      ct = Math.cos(tilt);
      st = Math.sin(tilt);

      let breath = effects === 'off' ? 0 : .021 * Math.sin(elapsed * 1.42);
      if (state === 'speaking' && effects !== 'off') {
        breath = .055 * Math.max(0, Math.sin(stateAge * 11)) ** 2;
      }
      if (state === 'listening' && effects !== 'off') {
        breath *= 1.8;
      }
      const base = Math.min(width, height);
      scale = base * .279 * (radius + breath);

      ctx.clearRect(0, 0, width, height);
      ctx.globalAlpha = Math.min(1, light * (1 + breath * 4));
      ctx.fillStyle = halo;
      ctx.fillRect(0, 0, width, height);
      ctx.globalAlpha = 1;
      paintOrbits();
      paintParticles();
      paintCode();
      paintPulses();
    }

    function fit() {
      const box = canvas.getBoundingClientRect();
      width = box.width;
      height = box.height;
      if (!width || !height) return;
      const limit = effects === 'full' ? 1.5 : 1;
      const density = Math.min(devicePixelRatio || 1, limit, 960 / Math.max(width, height));
      canvas.width = Math.round(width * density);
      canvas.height = Math.round(height * density);
      ctx.setTransform(density, 0, 0, density, 0, 0);
      mx = width * .5;
      my = height * .5;
      const size = Math.min(width, height);
      halo = ctx.createRadialGradient(mx, my, 0, mx, my, size * .47);
      halo.addColorStop(0, 'rgba(0, 74, 34, .43)');
      halo.addColorStop(.52, 'rgba(10, 124, 54, .23)');
      halo.addColorStop(.66, 'rgba(13, 135, 57, .15)');
      halo.addColorStop(1, 'rgba(0, 88, 37, 0)');
      draw(0, true);
    }

    function tick(now) {
      frame = 0;
      if (!active || effects === 'off' || document.hidden) return;
      const interval = effects === 'full' ? 1000 / 30 : 1000 / 12;
      if (!deadline || now >= deadline - 1) {
        const delta = previous ? Math.min(.09, (now - previous) / 1000) : interval / 1000;
        deadline = now + interval - (deadline ? Math.max(0, now - deadline) % interval : 0);
        previous = now;
        draw(delta);
      }
      frame = requestAnimationFrame(tick);
    }

    function start() {
      if (active && effects !== 'off' && !document.hidden && !frame) {
        frame = requestAnimationFrame(tick);
      }
    }

    function pause() {
      if (frame) cancelAnimationFrame(frame);
      frame = previous = deadline = 0;
    }

    new ResizeObserver(fit).observe(canvas);
    return {
      setState(next) {
        if (!Object.hasOwn(PROFILES, next) || next === state) return;
        state = next;
        stateAge = 0;
        if (state === 'executing') lastExecution = elapsed;
        if (effects === 'off') draw(0, true);
      },
      setEffects(mode) {
        if (!['full', 'reduced', 'off'].includes(mode) || mode === effects) return;
        pause();
        effects = mode;
        fit();
        start();
      },
      setActive(visible) {
        if (visible === active) return;
        active = visible;
        if (active) {
          fit();
          start();
        } else {
          pause();
        }
      },
    };
  };
})();
