import { t } from "./i18n.ts";

export type ApiRequest = <T>(
  path: string,
  method?: string,
  body?: unknown,
) => Promise<T>;

export const requestApi: ApiRequest = async (path, method = "GET", body) => {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch("/api/v1/" + path, {
      method,
      keepalive: path === "browser/progress",
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
    if (!response.ok) {
      let detail = t("Anfrage fehlgeschlagen");
      let code = "";
      try {
        const data = await response.json();
        if (typeof data.error?.message === "string")
          detail = data.error.message;
        code = data.error?.code || "";
      } catch {}
      throw Object.assign(new Error(detail), { status: response.status, code });
    }
    return await response.json();
  } finally {
    clearTimeout(timeout);
  }
};
