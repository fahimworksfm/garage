import { getStore } from "@netlify/blobs";
import { BAYS, json, clean, isAdmin, hasInvite, needInvite, driverKey, driverId, photoToken, photoCheckOn, safeEqual } from "../../lib/garage.mjs";

const BODIES = ["coupe", "sedan", "hatch", "suv", "truck"];
const FINISHES = ["gloss", "matte", "metal"];
const GLOWS = ["none", "cyan", "magenta", "lime", "amber"];
const MAX_NOTES = 12;

function sanitize(input) {
  const pick = (v, list, d) => (list.includes(v) ? v : d);
  return {
    tag: clean(input.tag, 24),
    make: clean(input.make, 20),
    model: clean(input.model, 24),
    year: clean(input.year, 4).replace(/\D/g, ""),
    plate: clean(input.plate, 8).toUpperCase().replace(/[^A-Z0-9 -]/g, ""),
    body: pick(input.body, BODIES, "sedan"),
    paint: /^#[0-9a-fA-F]{6}$/.test(input.paint || "") ? input.paint : "#3E454D",
    finish: pick(input.finish, FINISHES, "gloss"),
    glow: pick(input.glow, GLOWS, "none"),
  };
}

const publicView = (car, key) => {
  if (!car) return null;
  const { key: owner, notes = [], ...rest } = car;
  const me = key ? driverId(key) : "";
  return {
    ...rest,
    mine: !!key && owner === key,
    notes: notes.map(({ by, ...n }) => ({ ...n, mine: !!me && by === me })),
  };
};

// read-modify-write on one bay document, retried if someone else wrote in between
async function updateCar(store, no, change) {
  for (let attempt = 0; attempt < 4; attempt++) {
    const cur = await store.getWithMetadata(no, { type: "json" });
    if (!cur) return { error: json({ error: "That bay is empty now." }, 404) };
    const out = change(cur.data);
    if (out instanceof Response) return { error: out };
    const res = await store.setJSON(no, out, { onlyIfMatch: cur.etag });
    if (!res || res.modified !== false) return { car: out };
  }
  return { error: json({ error: "The bay is busy. Try again." }, 409) };
}

export default async (req) => {
  if (!hasInvite(req)) return needInvite();
  const store = getStore({ name: "garage-bays", consistency: "strong" });
  const photos = getStore({ name: "garage-photos", consistency: "strong" });
  const seg = new URL(req.url).pathname.split("/").filter(Boolean);
  const key = driverKey(req);
  const admin = isAdmin(req);

  // ---- photos ----
  if (seg[1] === "photos") {
    if (req.method !== "GET" || !BAYS.includes(seg[2])) return json({ error: "Not found." }, 404);
    const data = await photos.get(seg[2], { type: "arrayBuffer" });
    if (!data) return json({ error: "No photo." }, 404);
    return new Response(data, { headers: { "content-type": "image/jpeg", "cache-control": "private, max-age=31536000, immutable" } });
  }

  const no = seg[2];

  if (req.method === "GET" && !no) {
    const entries = await Promise.all(BAYS.map((b) => store.get(b, { type: "json" })));
    const cars = {};
    BAYS.forEach((b, i) => { if (entries[i]) cars[b] = publicView(entries[i], key); });
    return json({ cars, admin });
  }

  if (!BAYS.includes(no)) return json({ error: "That bay does not exist." }, 404);
  if (key.length < 16 && !admin) return json({ error: "Missing driver key." }, 400);

  // ---- wiper notes ----
  if (seg[3] === "notes") {
    if (req.method === "POST" && !seg[4]) {
      let body; try { body = await req.json(); } catch { return json({ error: "Send the note as JSON." }, 400); }
      const text = clean(body?.text, 140), from = clean(body?.from, 24) || "Someone";
      if (!text) return json({ error: "Write something first." }, 400);
      const note = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), from, text, at: Date.now(), by: driverId(key) };
      const r = await updateCar(store, no, (car) => ({ ...car, notes: [...(car.notes || []), note].slice(-MAX_NOTES) }));
      return r.error || json({ car: publicView(r.car, key) }, 201);
    }
    if (req.method === "DELETE" && seg[4]) {
      const r = await updateCar(store, no, (car) => {
        const note = (car.notes || []).find((n) => n.id === seg[4]);
        if (!note) return car;
        const allowed = admin || car.key === key || note.by === driverId(key);
        if (!allowed) return json({ error: "Only the car's driver or the note's writer can remove it." }, 403);
        return { ...car, notes: car.notes.filter((n) => n.id !== seg[4]) };
      });
      return r.error || json({ car: publicView(r.car, key) });
    }
    return json({ error: "Method not allowed." }, 405);
  }

  if (req.method === "PUT") {
    let body;
    try { body = await req.json(); } catch { return json({ error: "Send the car as JSON." }, 400); }
    const car = sanitize(body || {});
    if (!car.tag || !car.make || !car.model) return json({ error: "Add your name, make and model." }, 400);
    let photo = null;
    if (typeof body.photo === "string") {
      if (body.photo.length > 900_000 || !/^[A-Za-z0-9+/=]+$/.test(body.photo)) return json({ error: "That photo is too large." }, 413);
      photo = Buffer.from(body.photo, "base64");
      if (photo.length < 1000 || photo[0] !== 0xff || photo[1] !== 0xd8) return json({ error: "Photos must be JPEG images." }, 400);
      // every stored photo must have passed the photo check, when photo reading is switched on
      if (photoCheckOn() && !(typeof body.photoToken === "string" && safeEqual(body.photoToken, photoToken(photo))))
        return json({ error: "That photo hasn't been checked. Upload it again." }, 400);
    }
    const now = Date.now();
    const existing = await store.getWithMetadata(no, { type: "json" });
    if (existing) {
      if (existing.data?.key !== key) return json({ error: "Someone else is parked in this bay." }, 409);
      const photoV = photo ? now : body.removePhoto ? 0 : existing.data.photo || 0;
      const next = { ...car, photo: photoV, notes: existing.data.notes || [], key, parkedAt: existing.data.parkedAt || now };
      const res = await store.setJSON(no, next, { onlyIfMatch: existing.etag });
      if (res && res.modified === false) return json({ error: "The bay changed. Try again." }, 409);
      if (photo) await photos.set(no, photo);
      else if (body.removePhoto) await photos.delete(no);
      return json({ car: publicView(next, key) });
    }
    const next = { ...car, photo: photo ? now : 0, notes: [], key, parkedAt: now };
    const res = await store.setJSON(no, next, { onlyIfNew: true });
    if (res && res.modified === false) return json({ error: "Someone just took this bay." }, 409);
    if (photo) await photos.set(no, photo);
    else await photos.delete(no);
    return json({ car: publicView(next, key) }, 201);
  }

  if (req.method === "DELETE") {
    const existing = await store.get(no, { type: "json" });
    if (!existing) return json({ ok: true });
    if (existing.key !== key && !admin) return json({ error: "Only the driver can pull this car out." }, 403);
    await store.delete(no);
    await photos.delete(no);
    return json({ ok: true });
  }

  return json({ error: "Method not allowed." }, 405);
};

export const config = { path: ["/api/bays", "/api/bays/:no", "/api/bays/:no/notes", "/api/bays/:no/notes/:id", "/api/photos/:no"] };
