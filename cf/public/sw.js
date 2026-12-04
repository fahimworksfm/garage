// Garage B1 service worker: always uses the network (the garage is live data);
// it only steps in to show a friendly page when the phone is offline.
const OFFLINE = `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Garage B1</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#140F33;color:#fff;font:700 16px system-ui,sans-serif;text-align:center">
<div><div style="display:inline-grid;place-items:center;width:64px;height:60px;border-radius:16px;background:#FFD23F;color:#2A1C00;box-shadow:0 5px 0 #B88A00;font:900 40px system-ui,sans-serif">G</div>
<p style="margin:18px 0 6px;font-weight:700;font-size:22px">No signal down here!</p><p style="margin:0;color:#D9D3FF">You're offline. The garage will load when you're back online.</p>
<p><button onclick="location.reload()" style="margin-top:10px;padding:12px 24px;border-radius:16px;background:#FFD23F;color:#2A1C00;border:0;box-shadow:0 4px 0 #B88A00;font:900 16px system-ui,sans-serif">Try again</button></p></div>`;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, { headers: { "content-type": "text/html; charset=utf-8" } })));
});
