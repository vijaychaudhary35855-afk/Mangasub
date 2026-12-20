// Cloudflare Pages Function: /api/* ko Render backend par proxy karta hai.
// Pages project me BACKEND_URL env var set karna hoga, jaise
// https://mangasub-backend.onrender.com  (aakhir me slash nahi)
//
// Render free 15 minute me so jata hai; jaagte waqt pehli request par
// 502/503 aa sakta hai. GET request hum khud kuch baar dobara try karte
// hain taaki user ko "Server error (502)" na dikhe.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function onRequest(context) {
  const { request, env } = context;
  const backend = (env.BACKEND_URL || "").replace(/\/+$/, "");
  if (!backend) {
    return new Response(
      JSON.stringify({ detail: "Backend abhi juda nahi hai. Thodi der me dobara try karo." }),
      { status: 503, headers: { "Content-Type": "application/json" } }
    );
  }
  const url = new URL(request.url);
  const target = backend + url.pathname + url.search;
  const headers = new Headers(request.headers);
  headers.delete("host");
  const isGet = request.method === "GET" || request.method === "HEAD";
  // GET: backend jaagne tak dobara try. POST body dobara nahi bheja ja
  // sakta, isliye ek hi baar (frontend wake ping pehle jaga deta hai).
  const attempts = isGet ? 7 : 1;
  for (let attempt = 0; attempt < attempts; attempt++) {
    if (attempt > 0) await sleep(6000);
    const init = { method: request.method, headers, redirect: "manual" };
    if (!isGet) {
      init.body = request.body;
      init.duplex = "half";
    }
    try {
      const resp = await fetch(target, init);
      if (isGet && (resp.status === 502 || resp.status === 503) && attempt < attempts - 1) {
        continue; // backend abhi jaag raha hai
      }
      return resp;
    } catch (e) {
      if (!isGet) break;
    }
  }
  return new Response(
    JSON.stringify({ detail: "Backend jaag raha hai ya jawab nahi de raha. Thoda ruko, fir dobara try karo." }),
    { status: 503, headers: { "Content-Type": "application/json" } }
  );
}
