export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

const errors: Record<number, string> = {
  0: "网络连接中断，请检查连接后重试。",
  401: "登录已过期，请重新登录。",
  403: "此操作未获授权，请刷新后重试。",
  404: "这条记录已不存在或当前账号无法访问。",
  409: "状态已变化，请重新核对后再试。",
  410: "这项结果已过期，请重新查询。",
  422: "请核对输入条件。",
  503: "服务暂不可用，请稍后重试。",
};

export type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  version?: number;
  formToken?: string;
  suggestionId?: string;
};
export type Api = <T>(path: string, options?: RequestOptions) => Promise<T>;

export function createApi(csrf?: string, expire?: () => void): Api {
  return async <T>(path: string, opts: RequestOptions = {}): Promise<T> => {
    const method = opts.method ?? "GET";
    const headers = new Headers();
    if (csrf && method !== "GET") headers.set("X-CSRF-Token", csrf);
    if (opts.body !== undefined) headers.set("Content-Type", "application/json");
    if (Number.isSafeInteger(opts.version)) headers.set("If-Match", '"' + opts.version + '"');
    if (opts.formToken) headers.set("X-Task-Form", opts.formToken);
    if (opts.suggestionId) headers.set("X-Task-Suggestion", opts.suggestionId);
    let response: Response;
    try {
      response = await fetch("/api/v2" + path, {
        method, headers, signal: opts.signal,
        credentials: "same-origin", cache: "no-store",
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      });
    } catch (error) {
      if (opts.signal?.aborted) throw error;
      throw new ApiError(0, "NETWORK", errors[0]);
    }
    const packet = await response.json().catch(() => null);
    if (!response.ok || packet === null) {
      if (response.status === 401) expire?.();
      throw new ApiError(response.ok ? 502 : response.status, packet?.error?.code ?? "BAD_RESPONSE",
        errors[response.status] ?? "服务未能处理这次请求。");
    }
    return packet as T;
  };
}

export const describeError = (error: unknown) => error instanceof ApiError
  ? error.message : "页面暂时无法加载，请重试。";

export const segment = encodeURIComponent;

