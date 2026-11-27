// Shared helpers for the garage's Netlify Functions.
import { createHash, createHmac, timingSafeEqual } from "node:crypto";

export const BAYS = Array.from({ length: 30 }, (_, i) => String(i + 1).padStart(2, "0"));

export const json = (body, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store", ...headers },
  });

export const clean = (v, max) => String(v ?? "").replace(/[\u0000-\u001f<>]/g, "").trim().slice(0, max);
export const sha = (v) => createHash("sha256").update(v).digest("hex");
const digest = (v) => createHash("sha256").update(String(v)).digest();
export const safeEqual = (a, b) => timingSafeEqual(digest(a), digest(b));

const env = (name) => (globalThis.Netlify?.env?.get(name) ?? process.env[name] ?? "").trim();

export function isAdmin(req) {
  const secret = env("ADMIN_KEY");
  const given = req.headers.get("x-admin-key") || "";
  return !!secret && !!given && safeEqual(secret, given);
}

// ---- invite code: one shared code, remembered by an HttpOnly cookie ----
const COOKIE = "garage_invite";
const inviteToken = () => {
  const code = env("INVITE_CODE");
  return code ? createHmac("sha256", code).update("garage-invite-v1").digest("hex").slice(0, 40) : "";
};
const cookieValue = (req, name) => {
  const m = (req.headers.get("cookie") || "").match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)"));
  return m ? m[1] : "";
};
export const inviteRequired = () => !!env("INVITE_CODE");
export function hasInvite(req) {
  if (!inviteRequired() || isAdmin(req)) return true;
  const got = cookieValue(req, COOKIE);
  return !!got && safeEqual(got, inviteToken());
}
export function checkInviteCode(code) {
  const real = env("INVITE_CODE");
  return !!real && safeEqual(real.toLowerCase(), String(code || "").trim().toLowerCase());
}
export const inviteCookie = () =>
  `${COOKIE}=${inviteToken()}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax`;
export const needInvite = () => json({ error: "This garage is invite-only. Enter the invite code.", needInvite: true }, 401);

// ---- driver key: random per browser, or restored by signing in ----
export const driverKey = (req) => clean(req.headers.get("x-driver-key"), 64);
export const driverId = (key) => sha("driver:" + key).slice(0, 24); // public-safe id, never the key itself

// ---- photo check tokens: proof that /api/identify approved a photo ----
const photoSecret = () => env("ADMIN_KEY") + "|" + env("INVITE_CODE") + "|garage-photo-v1";
export const photoToken = (bytes) => createHmac("sha256", photoSecret()).update(bytes).digest("hex").slice(0, 40);
export const photoCheckOn = () => !!env("ANTHROPIC_API_KEY");
export const dailyPhotoLimit = () => parseInt(env("DAILY_PHOTO_LIMIT") || "150", 10) || 150;
