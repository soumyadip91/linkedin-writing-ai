import createClient from "openapi-fetch";

import { ApiError } from "./errors";
import { createApiFetch } from "./fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

function baseUrl(): string {
  return typeof window === "undefined" ? (process.env.API_ORIGIN ?? "http://127.0.0.1:8000") : window.location.origin;
}

export const api = createClient<paths>({
  baseUrl: baseUrl(),
  credentials: "include",
  fetch: createApiFetch(),
});

/** Return `data` or throw an ApiError built from the problem response. */
export async function unwrap<T>(
  promise: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await promise;
  if (!response.ok || error !== undefined) {
    throw await ApiError.fromResponse(response, error);
  }
  return data as T;
}
