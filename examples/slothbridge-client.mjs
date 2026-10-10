/** Backend-only consumer. Node 18+; never ship the key to browser JavaScript. */
export class SlothBridgeClient {
  constructor(baseUrl, apiKey) {
    const url = new URL(baseUrl);
    if (url.protocol !== "https:" && !(url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname))) {
      throw new Error("Use HTTPS outside localhost");
    }
    this.baseUrl = url.origin;
    this.apiKey = apiKey;
  }

  async request(path, { method = "GET", body, query = {} } = {}) {
    const url = new URL(path, this.baseUrl);
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null) url.searchParams.set(key, String(value));
    }
    const response = await fetch(url, {
      method,
      headers: {
        Authorization: `Bearer ${this.apiKey}`,
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(30_000),
      redirect: "error",
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`SlothBridge request failed: HTTP ${response.status}`);
    return response.status === 204 ? undefined : response.json();
  }

  connections() { return this.request("/v1/connections"); }
  authorize(platform, label) {
    return this.request(`/v1/oauth/${encodeURIComponent(platform)}/authorize`, {
      method: "POST", body: { label },
    });
  }
  sync(connectionId, period = {}) {
    return this.request(`/v1/connections/${encodeURIComponent(connectionId)}/sync`, {
      method: "POST", body: period,
    });
  }
  job(jobId) { return this.request(`/v1/sync-jobs/${encodeURIComponent(jobId)}`); }
  orders(query = {}) { return this.request("/v1/orders", { query }); }
  products(query = {}) { return this.request("/v1/products", { query }); }
  summary(query = {}) { return this.request("/v1/analytics/summary", { query }); }
}

// Example inside SlothMint or the seller's backend:
// const bridge = new SlothBridgeClient(process.env.SLOTHBRIDGE_URL, process.env.SLOTHBRIDGE_API_KEY);
// const data = await bridge.summary({ platform: "mercado_livre" });
// Another tenant's key returns that tenant's data, using the same API deployment.
