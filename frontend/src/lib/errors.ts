import { isAxiosError } from "axios";

/**
 * Turn any API error into a short, human-readable message.
 *
 * FastAPI returns `detail` as a string for app errors but as an array of
 * objects for 422 validation errors; rendering that array directly in a toast
 * crashes React, so it is flattened here.
 */
export function getApiErrorMessage(err: unknown, fallback = "Something went wrong"): string {
  if (!isAxiosError(err)) {
    return err instanceof Error && err.message ? err.message : fallback;
  }

  if (!err.response) {
    return "Cannot reach the server. Check your connection and try again.";
  }

  const { status, headers } = err.response;
  const data = err.response.data as { detail?: unknown; request_id?: string } | undefined;
  const detail = data?.detail;

  if (status === 429) {
    const retryAfter = Number(headers?.["retry-after"]);
    return Number.isFinite(retryAfter) && retryAfter > 0
      ? `Too many requests. Try again in ${retryAfter}s.`
      : "Too many requests. Please slow down.";
  }

  if (typeof detail === "string" && detail) {
    if (status >= 500 && data?.request_id) {
      return `${detail} (ref ${data.request_id.slice(0, 8)})`;
    }
    return detail;
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string; loc?: unknown[] };
    const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : undefined;
    const msg = first.msg ?? "Invalid input";
    return typeof field === "string" && field !== "body" ? `${field}: ${msg}` : msg;
  }

  if (status >= 500) return "The server ran into a problem. Please try again.";
  return fallback;
}
