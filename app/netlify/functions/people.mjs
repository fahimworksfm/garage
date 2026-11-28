import { getStore } from "@netlify/blobs";
import { randomBytes, scrypt as scryptCb, timingSafeEqual } from "node:crypto";
import { promisify } from "node:util";
import { BAYS, json, clean, hasInvite, needInvite, checkInviteCode, inviteCookie, inviteRequired, driverKey, driverId } from "../../lib/garage.mjs";

const scrypt = promisify(scryptCb);
const FAIL_LIMIT = 5, LOCK_MS = 15 * 60 * 1000, ACTIVE_MS = 70 * 1000;
const nameId = (n) => clean(n, 20).toLowerCase().replace(/\s+/g, " ");
const validName = (n) => /^[a-z0-9][a-z0-9 _.-]{1,19}$/.test(nameId(n));
const hashPin = async (pin, salt) => (await scrypt(pin, salt, 32)).toString("hex");

const inviteTries = new Map(); // best-effort per-instance throttle on invite guesses

export default async (req) => {
  const seg = new URL(req.url).pathname.split("/").filter(Boolean);
  const route = seg[1];

  // ---- invite code ----
  if (route === "invite") {
    if (req.method === "GET") return json({ required: inviteRequired(), ok: hasInvite(req) });
    if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
    const ip = req.headers.get("x-nf-client-connection-ip") || "x";
    const now = Date.now();
    const tries = (inviteTries.get(ip) || []).filter((t) => now - t < 10 * 60 * 1000);
    if (tries.length >= 10) return json({ error: "Too many tries. Wait a few minutes." }, 429);
    let body; try { body = await req.json(); } catch { body = {}; }
    if (!checkInviteCode(body.code)) { tries.push(now); inviteTries.set(ip, tries); return json({ error: "That code isn't right." }, 400); }
    return json({ ok: true }, 200, { "set-cookie": inviteCookie() });
  }

  if (!hasInvite(req)) return needInvite();
  const key = driverKey(req);
  if (key.length < 16) return json({ error: "Missing driver key." }, 400);
  const me = driverId(key);

  // ---- driver accounts ----
  if (route === "driver") {
    const drivers = getStore({ name: "garage-drivers", consistency: "strong" });
    if (req.method === "GET") {
      const link = await drivers.get("k:" + me, { type: "json" });
      if (!link) return json({ name: null });
      const d = await drivers.get("d:" + link.id, { type: "json" });
      return json({ name: d && d.key === key ? d.name : null });
    }
    if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
    let body; try { body = await req.json(); } catch { return json({ error: "Send JSON." }, 400); }
    const name = clean(body.name, 20), id = nameId(name), pin = String(body.pin || "");
    if (!validName(name)) return json({ error: "Names are 2–20 letters, numbers, spaces, dots or dashes." }, 400);
    if (!/^\d{4,8}$/.test(pin)) return json({ error: "Your PIN is 4 to 8 digits." }, 400);

    if (body.action === "register") {
      if (await drivers.get("k:" + me, { type: "json" })) return json({ error: "This browser already has a saved driver." }, 409);
      const salt = randomBytes(16).toString("hex");
      const doc = { name, salt, hash: await hashPin(pin, salt), key, fails: [], lockedUntil: 0, createdAt: Date.now() };
      const res = await drivers.setJSON("d:" + id, doc, { onlyIfNew: true });
      if (res && res.modified === false) return json({ error: "That name is taken. Pick another, or sign in if it's you." }, 409);
      await drivers.setJSON("k:" + me, { id });
      return json({ name });
    }

    if (body.action === "login") {
      const cur = await drivers.getWithMetadata("d:" + id, { type: "json" });
      const now = Date.now();
      if (!cur) return json({ error: "Wrong name or PIN." }, 400);
      const d = cur.data;
      if ((d.lockedUntil || 0) > now) return json({ error: "Too many wrong PINs. Try again in 15 minutes." }, 429);
      const ok = timingSafeEqual(Buffer.from(await hashPin(pin, d.salt), "hex"), Buffer.from(d.hash, "hex"));
      if (!ok) {
        const fails = (d.fails || []).filter((t) => now - t < LOCK_MS).concat(now);
        await drivers.setJSON("d:" + id, { ...d, fails, lockedUntil: fails.length >= FAIL_LIMIT ? now + LOCK_MS : 0 }, { onlyIfMatch: cur.etag });
        return json({ error: "Wrong name or PIN." }, 400);
      }
      if ((d.fails || []).length) await drivers.setJSON("d:" + id, { ...d, fails: [], lockedUntil: 0 }, { onlyIfMatch: cur.etag });
      await drivers.setJSON("k:" + driverId(d.key), { id });
      return json({ name: d.name, key: d.key });
    }
    return json({ error: "Unknown action." }, 400);
  }

  // ---- who's here ----
  if (route === "presence") {
    if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
    const presence = getStore({ name: "garage-presence", consistency: "strong" });
    let body; try { body = await req.json(); } catch { body = {}; }
    const now = Date.now();
    const bay = BAYS.includes(body.bay) ? body.bay : null;
    if (body.leaving) await presence.delete(me);
    else await presence.setJSON(me, { name: clean(body.name, 24) || "Guest", bay, at: now });
    const { blobs } = await presence.list();
    const rows = await Promise.all(blobs.map(async ({ key: k }) => [k, await presence.get(k, { type: "json" })]));
    const here = [];
    for (const [k, v] of rows) {
      if (!v) continue;
      if (now - v.at > 24 * 3600 * 1000) { await presence.delete(k); continue; }
      if (now - v.at <= ACTIVE_MS) here.push({ name: v.name, bay: v.bay, me: k === me });
    }
    return json({ here });
  }

  return json({ error: "Not found." }, 404);
};

export const config = { path: ["/api/invite", "/api/driver", "/api/presence"] };
