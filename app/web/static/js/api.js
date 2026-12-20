export class ApiError extends Error {
  constructor(code, message, status, field) {
    super(message);
    this.code = code;
    this.status = status;
    this.field = field;
  }
}

async function requestPayload(method, url, body) {
  const options = {
    method,
    credentials: "same-origin",
    headers: {},
  };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (response.status === 401 && !location.pathname.startsWith("/login")) {
    location.replace(`/login?next=${encodeURIComponent(location.pathname)}`);
    throw new ApiError("UNAUTHENTICATED", "请重新登录", 401);
  }
  let payload = {};
  try {
    payload = await response.json();
  } catch (err) {
    payload = {};
  }
  if (!response.ok || payload.ok === false) {
    const error = payload.error || {};
    throw new ApiError(error.code || `HTTP_${response.status}`, error.message || "请求失败", response.status, error.field);
  }
  return payload;
}

async function request(method, url, body) {
  const payload = await requestPayload(method, url, body);
  return payload.data ?? {};
}

/** 需要读取分页/统计等 meta 的场景使用。 */
export async function requestWithMeta(method, url, body) {
  const payload = await requestPayload(method, url, body);
  return { data: payload.data ?? [], meta: payload.meta || {} };
}

export const api = {
  get: (url) => request("GET", url),
  getWithMeta: (url) => requestWithMeta("GET", url),
  post: (url, body) => request("POST", url, body ?? {}),
  put: (url, body) => request("PUT", url, body ?? {}),
  patch: (url, body) => request("PATCH", url, body ?? {}),
  del: (url) => request("DELETE", url),
};

export async function raw(url) {
  const response = await fetch(url, { credentials: "same-origin" });
  if (!response.ok) throw new ApiError(`HTTP_${response.status}`, "请求失败", response.status);
  return response;
}
