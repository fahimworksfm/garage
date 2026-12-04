// Garage B1 on Cloudflare Workers: static page from ./public, API on /api/*, data in D1, photo reading via Groq.

const BAYS = Array.from({ length: 30 }, (_, i) => String(i + 1).padStart(2, "0"));
const BODIES = ["coupe", "sedan", "hatch", "suv", "truck"];
const FINISHES = ["gloss", "matte", "metal"];
const GLOWS = ["none", "cyan", "magenta", "lime", "amber"];
const MAX_SCAN = 25 * 1024 * 1024, SCAN_CHUNK = 1800 * 1024;
const MAX_NOTES = 12, FAIL_LIMIT = 5, LOCK_MS = 15 * 60 * 1000, ACTIVE_MS = 70 * 1000;
const enc = new TextEncoder();

// ---------- small helpers ----------
const json = (body, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store", ...headers } });
const clean = (v, max) => String(v ?? "").replace(/[\u0000-\u001f<>]/g, "").trim().slice(0, max);
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha = async (s) => hex(await crypto.subtle.digest("SHA-256", typeof s === "string" ? enc.encode(s) : s));
async function hmac(secret, data) {
  const k = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", k, typeof data === "string" ? enc.encode(data) : data));
}
async function safeEqual(a, b) { // constant-time compare of the SHA-256 digests
  const [x, y] = await Promise.all([sha(String(a)), sha(String(b))]);
  let d = 0; for (let i = 0; i < x.length; i++) d |= x.charCodeAt(i) ^ y.charCodeAt(i);
  return d === 0;
}
async function hashPin(pin, salt) {
  const k = await crypto.subtle.importKey("raw", enc.encode(pin), "PBKDF2", false, ["deriveBits"]);
  return hex(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: enc.encode(salt), iterations: 20000 }, k, 256));
}
const randomHex = (n) => hex(crypto.getRandomValues(new Uint8Array(n)));
const b64ToBytes = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
const cookieValue = (req, name) => (req.headers.get("cookie") || "").match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)"))?.[1] || "";

// ---------- access ----------
const isAdmin = async (req, env) => !!env.ADMIN_KEY && !!req.headers.get("x-admin-key") && safeEqual(env.ADMIN_KEY, req.headers.get("x-admin-key"));
const inviteToken = async (env) => env.INVITE_CODE ? (await hmac(env.INVITE_CODE, "garage-invite-v1")).slice(0, 40) : "";
async function hasInvite(req, env) {
  if (!env.INVITE_CODE || (await isAdmin(req, env))) return true;
  const got = cookieValue(req, "garage_invite");
  return !!got && safeEqual(got, await inviteToken(env));
}
const needInvite = () => json({ error: "This garage is invite-only. Enter the invite code.", needInvite: true }, 401);
const driverId = async (key) => (await sha("driver:" + key)).slice(0, 24);
const photoToken = async (env, bytes) => (await hmac((env.ADMIN_KEY || "") + "|" + (env.INVITE_CODE || "") + "|garage-photo-v1", bytes)).slice(0, 40);

// ---------- cars ----------
function sanitize(input) {
  const pick = (v, list, d) => (list.includes(v) ? v : d);
  return {
    tag: clean(input.tag, 24), make: clean(input.make, 20), model: clean(input.model, 24),
    year: clean(input.year, 4).replace(/\D/g, ""),
    plate: clean(input.plate, 8).toUpperCase().replace(/[^A-Z0-9 -]/g, ""),
    body: pick(input.body, BODIES, "sedan"),
    paint: /^#[0-9a-fA-F]{6}$/.test(input.paint || "") ? input.paint : "#3E454D",
    finish: pick(input.finish, FINISHES, "gloss"), glow: pick(input.glow, GLOWS, "none"),
  };
}
async function publicView(row, key) {
  const car = JSON.parse(row.data), me = key ? await driverId(key) : "";
  const { notes = [], ...rest } = car;
  return { ...rest, mine: !!key && row.owner === key, notes: notes.map(({ by, ...n }) => ({ ...n, mine: !!me && by === me })) };
}
const getRow = (env, no) => env.DB.prepare("SELECT no, data, owner, version FROM bays WHERE no = ?").bind(no).first();

async function updateCar(env, no, change) { // optimistic read-modify-write on one bay
  for (let attempt = 0; attempt < 4; attempt++) {
    const row = await getRow(env, no);
    if (!row) return { error: json({ error: "That bay is empty now." }, 404) };
    const out = await change(JSON.parse(row.data), row);
    if (out instanceof Response) return { error: out };
    const r = await env.DB.prepare("UPDATE bays SET data = ?, version = version + 1 WHERE no = ? AND version = ?").bind(JSON.stringify(out), no, row.version).run();
    if (r.meta.changes) return { row: { ...row, data: JSON.stringify(out) } };
  }
  return { error: json({ error: "The bay is busy. Try again." }, 409) };
}

async function bays(req, env, seg) {
  const key = clean(req.headers.get("x-driver-key"), 64), admin = await isAdmin(req, env);
  if (seg[1] === "photos") {
    if (req.method !== "GET" || !BAYS.includes(seg[2])) return json({ error: "Not found." }, 404);
    const r = await env.DB.prepare("SELECT img FROM photos WHERE no = ?").bind(seg[2]).first();
    if (!r) return json({ error: "No photo." }, 404);
    return new Response(new Uint8Array(r.img), { headers: { "content-type": "image/jpeg", "cache-control": "private, max-age=31536000, immutable" } });
  }
  if (seg[1] === "scans") {
    if (req.method !== "GET" || !BAYS.includes(seg[2])) return json({ error: "Not found." }, 404);
    const size = await env.DB.prepare("SELECT COUNT(*) AS n, SUM(LENGTH(data)) AS bytes FROM scan_chunks WHERE no = ?").bind(seg[2]).first();
    if (!size || !size.n) return json({ error: "No scan." }, 404);
    const bay = seg[2];
    let i = 0;
    const stream = new ReadableStream({
      async pull(ctrl) {
        const r = await env.DB.prepare("SELECT data FROM scan_chunks WHERE no = ? AND idx = ?").bind(bay, i++).first();
        if (r) ctrl.enqueue(new Uint8Array(r.data)); else ctrl.close();
      },
    });
    return new Response(stream, { headers: { "content-type": "model/gltf-binary", "content-length": String(size.bytes), "cache-control": "private, max-age=31536000, immutable" } });
  }
  const no = seg[2];
  if (req.method === "GET" && !no) {
    const { results } = await env.DB.prepare("SELECT no, data, owner FROM bays").all();
    const cars = {};
    for (const row of results) if (BAYS.includes(row.no)) cars[row.no] = await publicView(row, key);
    return json({ cars, admin });
  }
  if (!BAYS.includes(no)) return json({ error: "That bay does not exist." }, 404);
  if (key.length < 16 && !admin) return json({ error: "Missing driver key." }, 400);

  if (seg[3] === "scan") return scan(req, env, no, key, admin);
  if (seg[3] === "notes") {
    const me = await driverId(key);
    if (req.method === "POST" && !seg[4]) {
      let body; try { body = await req.json(); } catch { return json({ error: "Send the note as JSON." }, 400); }
      const text = clean(body?.text, 140), from = clean(body?.from, 24) || "Someone";
      if (!text) return json({ error: "Write something first." }, 400);
      const note = { id: Date.now().toString(36) + randomHex(2), from, text, at: Date.now(), by: me };
      const r = await updateCar(env, no, (car) => ({ ...car, notes: [...(car.notes || []), note].slice(-MAX_NOTES) }));
      return r.error || json({ car: await publicView(r.row, key) }, 201);
    }
    if (req.method === "DELETE" && seg[4]) {
      const r = await updateCar(env, no, (car, row) => {
        const note = (car.notes || []).find((n) => n.id === seg[4]);
        if (!note) return car;
        if (!(admin || row.owner === key || note.by === me)) return json({ error: "Only the car's driver or the note's writer can remove it." }, 403);
        return { ...car, notes: car.notes.filter((n) => n.id !== seg[4]) };
      });
      return r.error || json({ car: await publicView(r.row, key) });
    }
    return json({ error: "Method not allowed." }, 405);
  }

  if (req.method === "PUT") {
    let body; try { body = await req.json(); } catch { return json({ error: "Send the car as JSON." }, 400); }
    const car = sanitize(body || {});
    if (!car.tag || !car.make || !car.model) return json({ error: "Add your name, make and model." }, 400);
    let photo = null;
    if (typeof body.photo === "string") {
      if (body.photo.length > 900_000 || !/^[A-Za-z0-9+/=]+$/.test(body.photo)) return json({ error: "That photo is too large." }, 413);
      photo = b64ToBytes(body.photo);
      if (photo.length < 1000 || photo[0] !== 0xff || photo[1] !== 0xd8) return json({ error: "Photos must be JPEG images." }, 400);
      if (env.GROQ_API_KEY && !(typeof body.photoToken === "string" && (await safeEqual(body.photoToken, await photoToken(env, photo)))))
        return json({ error: "That photo hasn't been checked. Upload it again." }, 400);
    }
    const now = Date.now(), existing = await getRow(env, no);
    if (existing) {
      if (existing.owner !== key) return json({ error: "Someone else is parked in this bay." }, 409);
      const prev = JSON.parse(existing.data);
      const next = { ...car, photo: photo ? now : body.removePhoto ? 0 : prev.photo || 0, scan: prev.scan || 0, scanSize: prev.scanSize || 0, notes: prev.notes || [], parkedAt: prev.parkedAt || now };
      const r = await env.DB.prepare("UPDATE bays SET data = ?, version = version + 1 WHERE no = ? AND version = ?").bind(JSON.stringify(next), no, existing.version).run();
      if (!r.meta.changes) return json({ error: "The bay changed. Try again." }, 409);
      if (photo) await env.DB.prepare("INSERT OR REPLACE INTO photos (no, img) VALUES (?, ?)").bind(no, photo).run();
      else if (body.removePhoto) await env.DB.prepare("DELETE FROM photos WHERE no = ?").bind(no).run();
      return json({ car: await publicView({ data: JSON.stringify(next), owner: key }, key) });
    }
    const next = { ...car, photo: photo ? now : 0, scan: 0, scanSize: 0, notes: [], parkedAt: now };
    const r = await env.DB.prepare("INSERT INTO bays (no, data, owner) VALUES (?, ?, ?) ON CONFLICT(no) DO NOTHING").bind(no, JSON.stringify(next), key).run();
    if (!r.meta.changes) return json({ error: "Someone just took this bay." }, 409);
    if (photo) await env.DB.prepare("INSERT OR REPLACE INTO photos (no, img) VALUES (?, ?)").bind(no, photo).run();
    else await env.DB.prepare("DELETE FROM photos WHERE no = ?").bind(no).run();
    await env.DB.prepare("DELETE FROM scan_chunks WHERE no = ?").bind(no).run();
    return json({ car: await publicView({ data: JSON.stringify(next), owner: key }, key) }, 201);
  }

  if (req.method === "DELETE") {
    const existing = await getRow(env, no);
    if (!existing) return json({ ok: true });
    if (existing.owner !== key && !admin) return json({ error: "Only the driver can pull this car out." }, 403);
    await env.DB.batch([env.DB.prepare("DELETE FROM bays WHERE no = ?").bind(no), env.DB.prepare("DELETE FROM photos WHERE no = ?").bind(no), env.DB.prepare("DELETE FROM scan_chunks WHERE no = ?").bind(no)]);
    return json({ ok: true });
  }
  return json({ error: "Method not allowed." }, 405);
}


// ---------- 3D scans: one GLB per car, uploaded raw, stored in pieces ----------
const scanTries = new Map();
async function scan(req, env, no, key, admin) {
  const row = await getRow(env, no);
  if (!row) return json({ error: "That bay is empty now." }, 404);
  if (req.method === "DELETE") {
    if (row.owner !== key && !admin) return json({ error: "Only the driver can remove the scan." }, 403);
    await env.DB.prepare("DELETE FROM scan_chunks WHERE no = ?").bind(no).run();
    const r = await updateCar(env, no, (car) => ({ ...car, scan: 0, scanSize: 0 }));
    return r.error || json({ car: await publicView(r.row, key) });
  }
  if (req.method !== "PUT") return json({ error: "Method not allowed." }, 405);
  if (row.owner !== key) return json({ error: "Only the driver can add a scan to this car." }, 403);
  const now = Date.now();
  const tries = (scanTries.get(key) || []).filter((t) => now - t < 60 * 60 * 1000);
  if (tries.length >= 6) return json({ error: "That's a lot of uploads. Try again in an hour." }, 429);
  tries.push(now); scanTries.set(key, tries);
  const len = parseInt(req.headers.get("content-length") || "0", 10);
  if (len > MAX_SCAN) return json({ error: "Scans can be up to 25 MB. Export at a lower quality and try again." }, 413);
  const buf = new Uint8Array(await req.arrayBuffer());
  if (buf.length > MAX_SCAN) return json({ error: "Scans can be up to 25 MB. Export at a lower quality and try again." }, 413);
  // GLB header: magic "glTF", version 2, total length
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  if (buf.length < 20 || view.getUint32(0, true) !== 0x46546c67 || view.getUint32(4, true) !== 2 || view.getUint32(8, true) !== buf.length)
    return json({ error: "That isn't a GLB file. In your scan app, export as GLB (not USDZ or OBJ)." }, 400);
  await env.DB.prepare("DELETE FROM scan_chunks WHERE no = ?").bind(no).run();
  const stmts = [];
  for (let i = 0, off = 0; off < buf.length; i++, off += SCAN_CHUNK)
    stmts.push(env.DB.prepare("INSERT INTO scan_chunks (no, idx, data) VALUES (?, ?, ?)").bind(no, i, buf.subarray(off, off + SCAN_CHUNK)));
  for (let i = 0; i < stmts.length; i += 3) await env.DB.batch(stmts.slice(i, i + 3));
  const r = await updateCar(env, no, (car, cur) => (cur.owner === key ? { ...car, scan: now, scanSize: buf.length } : json({ error: "Someone else is parked in this bay." }, 409)));
  return r.error || json({ car: await publicView(r.row, key) });
}

// ---------- invite, drivers, presence ----------
const inviteTries = new Map();
async function invite(req, env) {
  if (req.method === "GET") return json({ required: !!env.INVITE_CODE, ok: await hasInvite(req, env) });
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
  const ip = req.headers.get("cf-connecting-ip") || "x", now = Date.now();
  const tries = (inviteTries.get(ip) || []).filter((t) => now - t < 10 * 60 * 1000);
  if (tries.length >= 10) return json({ error: "Too many tries. Wait a few minutes." }, 429);
  let body; try { body = await req.json(); } catch { body = {}; }
  const ok = !!env.INVITE_CODE && (await safeEqual(env.INVITE_CODE.trim().toLowerCase(), String(body.code || "").trim().toLowerCase()));
  if (!ok) { tries.push(now); inviteTries.set(ip, tries); return json({ error: "That code isn't right." }, 400); }
  return json({ ok: true }, 200, { "set-cookie": `garage_invite=${await inviteToken(env)}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax` });
}

const nameId = (n) => clean(n, 20).toLowerCase().replace(/\s+/g, " ");
async function driver(req, env, key) {
  const me = await driverId(key);
  if (req.method === "GET") {
    const link = await env.DB.prepare("SELECT id FROM driver_keys WHERE kid = ?").bind(me).first();
    if (!link) return json({ name: null });
    const d = await env.DB.prepare("SELECT name, key FROM drivers WHERE id = ?").bind(link.id).first();
    return json({ name: d && d.key === key ? d.name : null });
  }
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
  let body; try { body = await req.json(); } catch { return json({ error: "Send JSON." }, 400); }
  const name = clean(body.name, 20), id = nameId(name), pin = String(body.pin || "");
  if (!/^[a-z0-9][a-z0-9 _.-]{1,19}$/.test(id)) return json({ error: "Names are 2–20 letters, numbers, spaces, dots or dashes." }, 400);
  if (!/^\d{4,8}$/.test(pin)) return json({ error: "Your PIN is 4 to 8 digits." }, 400);

  if (body.action === "register") {
    if (await env.DB.prepare("SELECT 1 FROM driver_keys WHERE kid = ?").bind(me).first()) return json({ error: "This browser already has a saved driver." }, 409);
    const salt = randomHex(16);
    const r = await env.DB.prepare("INSERT INTO drivers (id, name, salt, hash, key, created_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING")
      .bind(id, name, salt, await hashPin(pin, salt), key, Date.now()).run();
    if (!r.meta.changes) return json({ error: "That name is taken. Pick another, or sign in if it's you." }, 409);
    await env.DB.prepare("INSERT OR REPLACE INTO driver_keys (kid, id) VALUES (?, ?)").bind(me, id).run();
    return json({ name });
  }
  if (body.action === "login") {
    const d = await env.DB.prepare("SELECT * FROM drivers WHERE id = ?").bind(id).first();
    const now = Date.now();
    if (!d) return json({ error: "Wrong name or PIN." }, 400);
    if (d.locked_until > now) return json({ error: "Too many wrong PINs. Try again in 15 minutes." }, 429);
    if (!(await safeEqual(await hashPin(pin, d.salt), d.hash))) {
      const fails = JSON.parse(d.fails || "[]").filter((t) => now - t < LOCK_MS).concat(now);
      await env.DB.prepare("UPDATE drivers SET fails = ?, locked_until = ? WHERE id = ?").bind(JSON.stringify(fails), fails.length >= FAIL_LIMIT ? now + LOCK_MS : 0, id).run();
      return json({ error: "Wrong name or PIN." }, 400);
    }
    await env.DB.batch([
      env.DB.prepare("UPDATE drivers SET fails = '[]', locked_until = 0 WHERE id = ?").bind(id),
      env.DB.prepare("INSERT OR REPLACE INTO driver_keys (kid, id) VALUES (?, ?)").bind(await driverId(d.key), id),
    ]);
    return json({ name: d.name, key: d.key });
  }
  return json({ error: "Unknown action." }, 400);
}

async function presence(req, env, key) {
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
  let body; try { body = await req.json(); } catch { body = {}; }
  const me = await driverId(key), now = Date.now();
  const bay = BAYS.includes(body.bay) ? body.bay : null;
  const stmts = [env.DB.prepare("DELETE FROM presence WHERE at < ?").bind(now - 24 * 3600 * 1000)];
  stmts.push(body.leaving ? env.DB.prepare("DELETE FROM presence WHERE kid = ?").bind(me)
    : env.DB.prepare("INSERT OR REPLACE INTO presence (kid, name, bay, at) VALUES (?, ?, ?, ?)").bind(me, clean(body.name, 24) || "Guest", bay, now));
  stmts.push(env.DB.prepare("SELECT kid, name, bay FROM presence WHERE at >= ?").bind(now - ACTIVE_MS));
  const out = await env.DB.batch(stmts);
  return json({ here: out[2].results.map((r) => ({ name: r.name, bay: r.bay, me: r.kid === me })) });
}

// ---------- photo reading via Groq (OpenAI-compatible API) ----------
const GROQ = "https://api.groq.com/openai/v1";
const PREFERRED = ["meta-llama/llama-4-maverick-17b-128e-instruct", "meta-llama/llama-4-scout-17b-16e-instruct", "qwen/qwen3.8-27b"];
let modelCache = { id: null, at: 0 };
async function pickModel(env) {
  if (env.GROQ_MODEL) return env.GROQ_MODEL;
  if (modelCache.id && Date.now() - modelCache.at < 6 * 3600 * 1000) return modelCache.id;
  try {
    const r = await fetch(GROQ + "/models", { headers: { authorization: "Bearer " + env.GROQ_API_KEY } });
    const ids = ((await r.json()).data || []).map((m) => m.id);
    const id = PREFERRED.find((p) => ids.includes(p)) || ids.find((m) => /llama-4|vision|[-_]vl|scout|maverick|qwen3\.[5-9]/i.test(m)) || PREFERRED[0];
    modelCache = { id, at: Date.now() };
    return id;
  } catch { return PREFERRED[0]; }
}
const PROMPT = `You identify cars from photos for a casual car-parking garage game. Look at the main vehicle in the photo.
Reply with only a JSON object with exactly these keys:
{"is_vehicle": boolean, "appropriate": boolean, "make": string, "model": string, "year": string, "body": "coupe"|"sedan"|"hatch"|"suv"|"truck", "paint_hex": "#RRGGBB", "finish": "gloss"|"matte"|"metal", "confidence": "high"|"medium"|"low"}
Rules: is_vehicle is true only if the photo clearly shows a car, SUV, pickup or similar road vehicle. appropriate is false if the photo shows nudity, gore, hateful symbols or anything unfit for a friendly shared garage; people incidentally in the shot are fine.
make and model: only what badges, grille, lights or shape actually show; otherwise "". model is without the make. year: four digits or "".
body: two-door, fastback and gran coupes -> coupe; four-door saloons -> sedan; small cars with a rear hatch and wagons -> hatch; SUVs and crossovers -> suv; pickups and vans -> truck.
paint_hex: the main bodywork colour under neutral light, not reflections or windows. finish: gloss for normal paint, matte for flat or satin wraps, metal for visibly metallic or pearl paint.`;

const recent = new Map();
async function identify(req, env, key) {
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
  if (!env.GROQ_API_KEY) return json({ error: "Photo reading isn't switched on for this garage yet. Fill your car in below." }, 503);
  const now = Date.now();
  const hits = (recent.get(key) || []).filter((t) => now - t < 10 * 60 * 1000);
  if (hits.length >= 8) return json({ error: "That's a lot of photos. Try again in a few minutes." }, 429);
  hits.push(now); recent.set(key, hits);
  let body; try { body = await req.json(); } catch { return json({ error: "Send the photo as JSON." }, 400); }
  const image = typeof body?.image === "string" ? body.image : "";
  if (!/^[A-Za-z0-9+/=]+$/.test(image) || image.length < 1000) return json({ error: "That photo didn't come through. Try another." }, 400);
  if (image.length > 2_000_000) return json({ error: "That photo is too large." }, 413);

  // garage-wide daily cap (approximate under concurrency)
  const day = new Date().toISOString().slice(0, 10), limit = parseInt(env.DAILY_PHOTO_LIMIT || "20", 10) || 20;
  const used = await env.DB.prepare("SELECT n FROM usage WHERE day = ?").bind(day).first();
  if ((used?.n || 0) >= limit) return json({ error: "The garage has used today's photo readings. Fill your car in below, or try tomorrow." }, 429);
  await env.DB.prepare("INSERT INTO usage (day, n) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET n = n + 1").bind(day).run();

  const model = await pickModel(env);
  const ask = (jsonMode) => fetch(GROQ + "/chat/completions", {
    method: "POST",
    headers: { authorization: "Bearer " + env.GROQ_API_KEY, "content-type": "application/json" },
    body: JSON.stringify({
      model, temperature: 0.2, max_tokens: 400,
      ...(jsonMode ? { response_format: { type: "json_object" } } : {}),
      messages: [{ role: "user", content: [
        { type: "text", text: PROMPT },
        { type: "image_url", image_url: { url: "data:image/jpeg;base64," + image } },
      ] }],
    }),
  });
  let res = await ask(true);
  if (res.status === 400) res = await ask(false); // some models reject JSON mode with images
  if (res.status === 401 || res.status === 403) return json({ error: "Photo reading isn't switched on for this garage yet. Fill your car in below." }, 503);
  if (res.status === 429) return json({ error: "Photo reading is busy. Try again in a minute." }, 429);
  if (!res.ok) {
    const detail = (await res.text()).slice(0, 300);
    console.error("groq", model, res.status, detail);
    return json({ error: "Couldn't read that photo. Try a different one.", ...((await isAdmin(req, env)) ? { detail: { model, status: res.status, body: detail } } : {}) }, 422);
  }
  let r;
  try {
    const text = (await res.json()).choices?.[0]?.message?.content || "";
    r = JSON.parse((text.match(/\{[\s\S]*\}/) || [""])[0]);
  } catch { return json({ error: "Couldn't read that photo. Fill your car in below." }, 422); }
  if (r.appropriate === false) return json({ error: "That photo can't be used in the garage. Try another." }, 422);
  if (!r.is_vehicle) return json({ error: "That doesn't look like a car. Try a photo with the whole car in it." }, 422);
  return json({
    make: clean(r.make, 20), model: clean(r.model, 24),
    year: /^\d{4}$/.test(String(r.year)) ? String(r.year) : "",
    body: BODIES.includes(r.body) ? r.body : "sedan",
    paint: /^#[0-9a-fA-F]{6}$/.test(r.paint_hex || "") ? r.paint_hex.toUpperCase() : null,
    finish: FINISHES.includes(r.finish) ? r.finish : "gloss",
    confidence: ["high", "medium", "low"].includes(r.confidence) ? r.confidence : "medium",
    photoToken: await photoToken(env, b64ToBytes(image)),
  });
}


// ---------- page files, stored in Workers KV (see upload-static.sh) ----------
const TYPES = { html: "text/html; charset=utf-8", jpg: "image/jpeg", js: "text/javascript; charset=utf-8", wasm: "application/wasm", png: "image/png", glb: "model/gltf-binary", webmanifest: "application/manifest+json" };
async function serveStatic(req, env, url) {
  if (req.method !== "GET" && req.method !== "HEAD") return new Response("Method not allowed", { status: 405 });
  const path = url.pathname === "/" ? "/index.html" : url.pathname;
  if (!/^\/(index\.html|sw\.js|manifest\.webmanifest|icons\/(icon-192|icon-512|maskable-512|apple-touch-icon)\.png|bays\/bay\d{2}\.jpg|vendor\/three\.bundle\.js|models\/garage\.glb|vendor\/draco\/(draco_decoder\.js|draco_wasm_wrapper\.js|draco_decoder\.wasm))$/.test(path)) return new Response("Not found", { status: 404 });
  const body = (await env.STATIC.get(path.slice(1), "arrayBuffer")) || (await env.STATIC.get(path, "arrayBuffer"));
  if (!body) return new Response("Not found", { status: 404 });
  const ext = path.split(".").pop();
  return new Response(req.method === "HEAD" ? null : body, {
    headers: {
      "content-type": TYPES[ext] || "application/octet-stream",
      "cache-control": ext === "html" || path === "/sw.js" || ext === "webmanifest" ? "no-cache" : "public, max-age=604800",
      "x-content-type-options": "nosniff",
    },
  });
}

// ---------- router ----------
export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (!url.pathname.startsWith("/api/")) return serveStatic(req, env, url);
    const seg = url.pathname.split("/").filter(Boolean);
    try {
      if (seg[1] === "invite") return await invite(req, env);
      if (!(await hasInvite(req, env))) return needInvite();
      if (seg[1] === "bays" || seg[1] === "photos" || seg[1] === "scans") return await bays(req, env, seg);
      const key = clean(req.headers.get("x-driver-key"), 64);
      if (key.length < 16) return json({ error: "Missing driver key." }, 400);
      if (seg[1] === "driver") return await driver(req, env, key);
      if (seg[1] === "presence") return await presence(req, env, key);
      if (seg[1] === "identify") return await identify(req, env, key);
      if (seg[1] === "models" && (await isAdmin(req, env))) { // admin-only: which Groq models this key can use
        if (!env.GROQ_API_KEY) return json({ error: "No Groq key set." }, 503);
        const r = await fetch(GROQ + "/models", { headers: { authorization: "Bearer " + env.GROQ_API_KEY } });
        const d = await r.json().catch(() => ({}));
        return json({ status: r.status, picked: await pickModel(env), models: (d.data || []).map((m) => m.id).sort() });
      }
      return json({ error: "Not found." }, 404);
    } catch (e) {
      console.error(e && e.stack || e);
      return json({ error: "Something went wrong. Try again." }, 500);
    }
  },
};
