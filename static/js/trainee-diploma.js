(() => {
  'use strict';
  const dialog = document.getElementById('diploma-celebration');
  const launch = document.querySelector('[data-diploma-launch]');
  if (!launch || !dialog?.showModal) return;

  // Keep the original file link usable without JS, in older browsers and for modified clicks.
  launch.setAttribute('aria-haspopup', 'dialog');
  launch.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    dialog.showModal();
    event.preventDefault();
    dialog.scrollTop = 0;
    paint();
  });
  dialog.querySelector('.diploma-close').addEventListener('click', () => dialog.close());
  dialog.querySelector('.diploma-view').addEventListener('click', () => dialog.close());

  // Two layers keep the Academy home page's star field and ribbons off the animation loop.
  const sky = dialog.querySelector('.diploma-sky').getContext('2d');
  const ink = dialog.querySelector('.diploma-fireworks').getContext('2d');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let width, height, size, frame;
  const sparks = [];
  const glows = [];

  function drawSky() {
    let seed = 1206;
    const random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296);
    const stars = Math.min(1150, width * height / 1100);
    for (let i = 0; i < stars; i++) {
      const x = random() * width, y = random() * height;
      sky.globalAlpha = .15 + random() * .62;
      sky.fillStyle = i % 4 ? '#cdd9f6' : '#ffd6a8';
      sky.beginPath();
      sky.arc(x, y, .3 + random() ** 3, 0, 2 * Math.PI);
      sky.fill();
      if (i % 41 === 0) {
        sky.fillRect(x - 3, y - .4, 6, .8);
        sky.fillRect(x - .4, y - 4, .8, 8);
      }
    }
    for (const gold of [false, true]) {
      const light = sky.createLinearGradient(0, 0, width, 0);
      const tones = gold ? ['#d98d51', '#ffe4ac', '#b77648', '#694b45', '#d2a167', '#fff1be']
        : ['#a1bef1', '#617eae', '#5a567d', '#a98283', '#849ee3', '#5d8bbd'];
      tones.forEach((tone, index) => light.addColorStop(index / (tones.length - 1), tone));
      sky.strokeStyle = light;
      sky.fillStyle = gold ? '#ffe4b2' : '#bfd8ff';
      for (let row = 0; row < 38; row++) {
        const f = row / 37 - .5;
        const a = gold ? .50 + .23*f : .98 - .18*f;
        const b = gold ? 1.26 - .16*f : .58 + .17*f;
        const c = gold ? 1.16 + .22*f : 1.17 - .22*f;
        const d = gold ? .61 - .16*f : .80 + .26*f;
        sky.globalAlpha = (gold ? .15 : .09) + .25 * Math.cos(f * 13) ** 6;
        sky.lineWidth = row % 13 ? .6 : 1.2;
        sky.beginPath();
        sky.moveTo(0, height*a);
        sky.bezierCurveTo(width/3, height*b, 2*width/3, height*c, width, height*d);
        sky.stroke();
        for (let i = 0; i < stars / 48; i++) {
          const t = random(), u = 1 - t;
          const y = u**3*a + 3*u*u*t*b + 3*u*t*t*c + t**3*d + (random() - .5) * random()**2 * .14;
          sky.globalAlpha = random() * .8;
          sky.beginPath();
          sky.arc(t * width, y * height, .35 + random() ** 4 * 1.25, 0, 2 * Math.PI);
          sky.fill();
        }
      }
    }
    sky.globalAlpha = 1;
  }

  // Timed bouquets adapted from Intégrale Academy's LaunchFireworks.
  function burst(x, y, radius, color, start) {
    glows.push({x, y, radius, color, start});
    const count = width < 600 ? 68 : 104;
    for (let i = 0; i < count; i++) {
      const angle = 2 * Math.PI * i / count + Math.random() * .075;
      const speed = radius * Math.sqrt(1 - Math.random() ** 2) * (i % 5 ? 1 + .34 * Math.random() : .57);
      sparks.push({
        x, y, start, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
        duration: 1.75 + Math.random() * .88, tail: .68 + Math.random() * .75,
        gravity: radius * (.12 + Math.random() * .09), width: .75 + Math.random(),
        color: i % 5 ? color : '#fff1c4'
      });
    }
  }

  const travel = age => (1 - Math.exp(-.86 * age)) / .86;
  function draw(time) {
    ink.clearRect(0, 0, width, height);
    ink.globalCompositeOperation = 'lighter';
    for (const g of glows) {
      const age = time - g.start;
      if (age < 0 || age > 1) continue;
      const radius = g.radius * (.3 + age);
      const glow = ink.createRadialGradient(g.x, g.y, 0, g.x, g.y, radius);
      glow.addColorStop(0, '#fff1c0');
      glow.addColorStop(.12, g.color + 'a0');
      glow.addColorStop(1, g.color + '00');
      ink.globalAlpha = .45 * (1 - age) ** 2;
      ink.fillStyle = glow;
      ink.fillRect(g.x - radius, g.y - radius, 2 * radius, 2 * radius);
    }
    for (const s of sparks) {
      const end = time - s.start;
      if (end <= 0 || end >= s.duration) continue;
      const start = Math.max(0, end - s.tail), mid = (start + end) / 2;
      const x = s.x + s.vx * travel(end), y = s.y + s.vy * travel(end) + s.gravity * end ** 2;
      const tx = s.x + s.vx * travel(start), ty = s.y + s.vy * travel(start) + s.gravity * start ** 2;
      const mx = s.x + s.vx * travel(mid), my = s.y + s.vy * travel(mid) + s.gravity * mid ** 2;
      const trail = ink.createLinearGradient(tx, ty, x, y);
      trail.addColorStop(0, s.color + '00');
      trail.addColorStop(.45, s.color + '50');
      trail.addColorStop(1, s.color);
      ink.globalAlpha = Math.min(1, (s.duration - end) * 1.45);
      ink.strokeStyle = trail;
      ink.lineWidth = s.width;
      ink.beginPath();
      ink.moveTo(tx, ty);
      ink.quadraticCurveTo(2 * mx - (tx + x) / 2, 2 * my - (ty + y) / 2, x, y);
      ink.stroke();
      ink.fillStyle = s.color;
      ink.fillRect(x - .9, y - .9, 1.8, 1.8);
    }
  }

  function stop() {
    cancelAnimationFrame(frame);
    sparks.length = glows.length = 0;
    ink?.clearRect(0, 0, width, height);
  }

  function paint() {
    if (!sky || !ink || !dialog.open || document.hidden) return;
    stop();
    width = dialog.clientWidth;
    height = dialog.clientHeight;
    if (!width || !height) return;
    size = Math.min(width, height);
    const scale = Math.min(devicePixelRatio || 1, 1.5, Math.sqrt(2400000 / (width * height)));
    for (const ctx of [sky, ink]) {
      ctx.canvas.width = Math.round(width * scale);
      ctx.canvas.height = Math.round(height * scale);
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
    }
    drawSky();
    const narrow = width < 700;
    burst(width * .15, height * (narrow ? .19 : .30), size * .26, '#ffcb79', 0);
    burst(width * .85, height * (narrow ? .15 : .23), size * .24, '#a8d7ff', .28);
    if (motion.matches) { draw(.94); return; }
    burst(width * .72, height * .11, size * .15, '#ffdb99', .86);
    burst(width * .27, height * .12, size * .17, '#c4b8ff', 1.21);
    burst(width * .08, height * (narrow ? .26 : .48), size * .19, '#ffa98e', 1.65);
    burst(width * .93, height * (narrow ? .23 : .45), size * .22, '#ffd38d', 1.91);
    for (let i = 0; i < (narrow ? 64 : 134); i++) {
      sparks.push({x: Math.random() * width, y: Math.random() * height * .30,
        vx: size * .02, vy: size * (.08 + .18 * Math.random()), gravity: size * .055,
        start: 2 + Math.random() * .5, duration: 1.3 + Math.random(), tail: .08 + Math.random() * .16,
        color: '#ffdc91', width: .5 + Math.random()});
    }
    const start = performance.now();
    let last = 0;
    function animate(now) {
      const seconds = (now - start) / 1000;
      if (seconds >= 4.8 || !dialog.open) { stop(); return; }
      if (now - last >= 1000 / 32) { draw(seconds); last = now; }
      frame = requestAnimationFrame(animate);
    }
    frame = requestAnimationFrame(animate);
  }

  dialog.addEventListener('close', stop);
  document.addEventListener('visibilitychange', () => { if (document.hidden && dialog.open) stop(); });
  window.addEventListener('resize', paint);
  motion.addEventListener('change', paint);
})();
