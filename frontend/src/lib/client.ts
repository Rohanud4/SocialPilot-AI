export async function api(path: string, body?: unknown, method?: string) {
  const upload = body instanceof FormData;
  const controller = new AbortController();
  const timeout = setTimeout(
    () => controller.abort(),
    upload ? 120000 : path === "posts" ? 25000 : 90000,
  );
  try {
    const response = await fetch("/api/" + path, {
      signal: controller.signal,
      method: method || (body ? "POST" : "GET"),
      body: upload ? body : JSON.stringify(body),
      headers: upload ? {} : { "Content-Type": "application/json" },
      cache: "no-store",
    });
    const data = await response.json().catch(() => null);
    if (controller.signal.aborted) throw Error("Timeout");
    if (response.status === 413)
      throw Error("File too large. Choose a file up to 100 MB.");
    if (!response.ok || data === null) {
      if (typeof data?.detail === "string") throw Error(data.detail);
      if (Array.isArray(data?.detail))
        throw Error(
          data.detail
            .map((e: any) =>
              [e.loc?.slice(1).join("."), e.msg].filter(Boolean).join(" – "),
            )
            .join(". "),
        );
      throw Error(
        "Service unavailable (HTTP " +
          response.status +
          "). Check the backend and try again.",
      );
    }
    return data;
  } catch (error) {
    if (controller.signal.aborted || error instanceof TypeError) {
      const reason = controller.signal.aborted
        ? "Request timed out."
        : "Connection interrupted.";
      throw Error(
        reason +
          (path === "posts"
            ? " Check Scheduled Posts before retrying this submission."
            : upload
              ? " Upload not confirmed. Check the file and retry."
              : " Check the backend connection."),
      );
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

export function scheduleUTC(value: string, now = Date.now()) {
  if (!value) return "";
  const when = Date.parse(value + "+05:30");
  if (!Number.isFinite(when))
    throw Error("Enter a valid date and time in IST.");
  if (when <= now)
    throw Error(
      "Choose a future date and time in IST. The selected time has passed.",
    );
  return new Date(when).toISOString();
}
export const date = (v: string) =>
  v
    ? new Date(v).toLocaleString("en-IN", {
        day: "numeric",
        month: "short",
        hour: "numeric",
        minute: "2-digit",
        timeZone: "Asia/Kolkata",
      })
    : "—";
export const day = (v: string) =>
  new Date(v).toLocaleString("en-IN", {
    day: "numeric",
    month: "short",
    timeZone: "Asia/Kolkata",
  });
export const id = () => crypto.randomUUID();
