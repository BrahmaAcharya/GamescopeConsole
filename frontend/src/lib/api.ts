// The console API client. Every write carries the console header (the server refuses writes without it).
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function handle(r: Response) {
  if (r.status === 204) return null;
  const text = await r.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!r.ok) {
    let msg = typeof body === "string" ? body : body?.detail ?? body?.error ?? `HTTP ${r.status}`;
    if (Array.isArray(msg)) msg = msg.map((d: any) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    if (r.status === 401) window.dispatchEvent(new CustomEvent("console:signed-out"));
    throw new ApiError(r.status, String(msg));
  }
  return body;
}

export async function get<T = any>(path: string): Promise<T> {
  return handle(await fetch(path, { credentials: "same-origin" }));
}

export async function send<T = any>(method: string, path: string, body?: any): Promise<T> {
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  return handle(
    await fetch(path, {
      method,
      credentials: "same-origin",
      headers: isForm ? { "X-Console": "1" } : { "Content-Type": "application/json", "X-Console": "1" },
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
    }),
  );
}

export const post = <T = any>(p: string, b?: any) => send<T>("POST", p, b ?? {});
export const put = <T = any>(p: string, b?: any) => send<T>("PUT", p, b ?? {});
export const patch = <T = any>(p: string, b?: any) => send<T>("PATCH", p, b ?? {});
