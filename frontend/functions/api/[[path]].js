// Cloudflare Pages Function: /api/* ko Render backend par proxy karta hai.
// Pages project me BACKEND_URL env var set karna hoga, jaise
// https://mangasub-backend.onrender.com  (aakhir me slash nahi)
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
  const init = { method: request.method, headers, redirect: "manual" };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = request.body;
    init.duplex = "half";
  }
  try {
    return await fetch(target, init);
  } catch (e) {
    return new Response(
      JSON.stringify({ detail: "Backend jawab nahi de raha. Thodi der me dobara try karo." }),
      { status: 502, headers: { "Content-Type": "application/json" } }
    );
  }
}
