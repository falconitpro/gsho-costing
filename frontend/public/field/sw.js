// В Cache API попадает только статическая оболочка. Ответы CRM никогда не кэшируются.
const version = "bh-field-4";
const paths = ["/field/index.html", "/field/field.js", "/field/field.css", "/field/app.webmanifest",
  "/brand/vector/berghaus-logo-on-dark.svg", "/brand/vector/berghaus-icon-dark.svg", "/favicon.ico", "/favicon.png"];
self.addEventListener("install", e => e.waitUntil(caches.open(version).then(c => c.addAll(paths))));
self.addEventListener("activate", e => e.waitUntil((async () => {
  for (const key of await caches.keys()) if (key.startsWith("bh-field-") && key !== version) await caches.delete(key);
  await self.clients.claim();
})()));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (u.origin === self.location.origin && paths.includes(u.pathname) && e.request.method === "GET") {
    e.respondWith(caches.open(version).then(async c => await c.match(u.pathname) || fetch(e.request)));
  }
});
