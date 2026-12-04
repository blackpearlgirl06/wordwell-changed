export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const entryRequests = new Set(["/auth/login", "/auth/register", "/auth/me", "/auth/logout"]);

export async function request(path, { method = "GET", body, signal, keepalive } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      method, headers, signal, keepalive, cache: "no-store",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0, "Couldn’t reach Wordwell. Check your connection and try again.");
  }
  if (response.status === 204) return null;
  if (response.status === 401 && !entryRequests.has(path.split("?")[0])) {
    window.dispatchEvent(new Event("wordwell:session-ended"));
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map((item) => item.msg).join(" ")
      : "Wordwell couldn’t complete that request. Try again.";
    throw new ApiError(response.status, message);
  }
  return data;
}

export function post(path, body) {
  return request(path, { method: "POST", body });
}
