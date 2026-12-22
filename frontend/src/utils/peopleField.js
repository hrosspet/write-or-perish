// The field of Introductions: where each person's light stands, in which
// order the lights are read, and which of them stay. Pure functions; the
// drawing is components/introductions/PeopleField.js.
//
// The lights are anonymous: a position belongs to nobody. What is true of
// the field are its numbers (how many people, how many read, how many
// written about, how many found), and only those come from the server.

/** A small seeded generator (mulberry32): the same seed, the same field. */
export function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const smooth = (from, to, v) => {
  const t = Math.max(0, Math.min(1, (v - from) / (to - from)));
  return t * t * (3 - 2 * t);
};

// The field thins out towards its edges, so it needs no frame.
function room(x, y) {
  return smooth(0, 0.07, x) * smooth(0, 0.07, 1 - x)
    * smooth(0, 0.2, y) * smooth(0, 0.2, 1 - y);
}

// Width to height the clusters are round at (between a phone's field and a
// wide screen's).
const ASPECT = 2.8;
const FIELD_SEED = 1847;

function gauss(rand) {
  const u = Math.max(1e-9, rand());
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * rand());
}

/** Position along a Hilbert curve: near in this order is near on the plain. */
export function alongPath(x, y, bits = 7) {
  const n = 1 << bits;
  let px = Math.min(n - 1, Math.floor(x * n));
  let py = Math.min(n - 1, Math.floor(y * n));
  let d = 0;
  for (let s = n >> 1; s > 0; s >>= 1) {
    const rx = (px & s) > 0 ? 1 : 0;
    const ry = (py & s) > 0 ? 1 : 0;
    d += s * s * ((3 * rx) ^ ry);
    if (ry === 0) {
      if (rx === 1) { px = n - 1 - px; py = n - 1 - py; }
      const t = px; px = py; py = t;
    }
  }
  return d;
}

/**
 * *people* lights, scattered as people live: some close together, many
 * alone. Each has x and y (0 to 1), size (0 to 1, mostly small), warmth
 * (0 to 1) and beat (its own slow rhythm). `order` is the order they are
 * read in: from one to a near one, so that reading looks like somebody
 * walking across the plain.
 */
export function makeField(people, seed = FIELD_SEED) {
  const n = Math.max(0, Math.floor(people || 0));
  const rand = seeded(seed);
  const places = [];
  const count = Math.max(4, Math.min(28, Math.round(Math.sqrt(n) / 1.6)));
  let total = 0;
  for (let i = 0; i < count; i += 1) {
    const weight = 0.25 + rand() ** 3 * 3;
    total += weight;
    places.push({
      x: 0.07 + rand() * 0.86, y: 0.16 + rand() * 0.68,
      spread: 0.012 + rand() * 0.034, upTo: total,
    });
  }
  // No two lights on one spot: a coarse grid of what is taken.
  const gap = n ? 0.34 * Math.sqrt(ASPECT / n) : 1;
  const taken = new Map();
  const cell = (x, y) => [Math.floor((x * ASPECT) / gap), Math.floor(y / gap)];
  const crowded = (x, y) => {
    const [cx, cy] = cell(x, y);
    for (let i = -1; i <= 1; i += 1) {
      for (let j = -1; j <= 1; j += 1) {
        for (const [ox, oy] of taken.get(`${cx + i},${cy + j}`) || []) {
          if (((x - ox) * ASPECT) ** 2 + (y - oy) ** 2 < gap * gap) return true;
        }
      }
    }
    return false;
  };
  const lights = [];
  for (let i = 0; i < n; i += 1) {
    let x = 0.5;
    let y = 0.5;
    for (let tries = 0; tries < 24; tries += 1) {
      if (rand() < 0.5) {
        const at = rand() * total;
        const place = places.find((p) => p.upTo >= at) || places[0];
        x = place.x + gauss(rand) * place.spread;
        y = place.y + gauss(rand) * place.spread * ASPECT;
      } else {
        x = rand();
        y = rand();
      }
      if (x <= 0 || x >= 1 || y <= 0 || y >= 1) continue;
      if (rand() > room(x, y)) continue;
      if (!crowded(x, y) || tries > 18) break;
    }
    x = Math.max(0.01, Math.min(0.99, x));
    y = Math.max(0.03, Math.min(0.97, y));
    const key = cell(x, y).join(',');
    if (!taken.has(key)) taken.set(key, []);
    taken.get(key).push([x, y]);
    lights.push({ x, y, size: rand() ** 3, warmth: rand(), beat: rand() });
  }
  // The path is bent and loosened a little: straight, its square corners
  // show once there are thousands.
  const bent = ({ x, y, beat }) => alongPath(
    Math.max(0, Math.min(0.999, x + 0.05 * Math.sin(9 * y + 2) + 0.025 * Math.sin(23 * y + 17 * x) + 0.03 * (beat - 0.5))),
    Math.max(0, Math.min(0.999, y + 0.08 * Math.sin(11 * x + 1) + 0.04 * Math.sin(29 * x - 13 * y) + 0.07 * (beat * 7 % 1 - 0.5))));
  const order = lights
    .map((l, i) => [bent(l), i])
    .sort((a, b) => a[0] - b[0])
    .map(([, i]) => i);
  return { lights, order };
}

/**
 * *count* of the lights in *among* (indices), spread over the field; the
 * same for the same seed. The best of a few random candidates each time.
 */
export function pickLights(lights, among, count, seed) {
  const rand = seeded(seed);
  const left = [...among];
  const picked = [];
  while (picked.length < count && left.length) {
    let best = 0;
    let bestFar = -1;
    for (let k = 0; k < 10; k += 1) {
      const at = Math.floor(rand() * left.length);
      const l = lights[left[at]];
      const far = picked.reduce((min, i) => Math.min(min,
        ((l.x - lights[i].x) * ASPECT) ** 2 + (l.y - lights[i].y) ** 2), 9);
      if (far > bestFar) { best = at; bestFar = far; }
    }
    picked.push(left.splice(best, 1)[0]);
  }
  return picked;
}

/**
 * The number shown after *dt* ms: on its way to the real one at *rate*
 * (lights a millisecond), and never past it.
 */
export function towards(shown, real, rate, dt) {
  return shown >= real ? real : Math.min(real, shown + rate * dt);
}
