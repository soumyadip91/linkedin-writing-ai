/** RFC 9457 problem details as returned by the API. */
export interface FieldError {
  field: string;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly errors: FieldError[];
  readonly retryAfter: number | null;

  constructor(status: number, code: string, detail: string, errors: FieldError[] = [], retryAfter: number | null = null) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.errors = errors;
    this.retryAfter = retryAfter;
  }

  static async fromResponse(response: Response, body?: unknown): Promise<ApiError> {
    let problem: Record<string, unknown> = {};
    if (body && typeof body === "object") {
      problem = body as Record<string, unknown>;
    } else {
      try {
        problem = (await response.clone().json()) as Record<string, unknown>;
      } catch {
        problem = {};
      }
    }
    const retryHeader = response.headers.get("retry-after");
    return new ApiError(
      response.status,
      typeof problem.code === "string" ? problem.code : "http_error",
      typeof problem.detail === "string" ? problem.detail : defaultMessage(response.status),
      Array.isArray(problem.errors) ? (problem.errors as FieldError[]) : [],
      retryHeader ? Number(retryHeader) : null,
    );
  }
}

function defaultMessage(status: number): string {
  if (status === 429) return "Too many attempts. Please wait a moment and try again.";
  if (status >= 500) return "Something went wrong on our side. Please try again.";
  return "The request could not be completed.";
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof TypeError) return "Could not reach the server. Check your connection and try again.";
  return "Something went wrong. Please try again.";
}
