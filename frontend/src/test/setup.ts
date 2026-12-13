import "@testing-library/jest-dom";

/**
 * Node 22 exposes Undici's global Request while jsdom provides its own
 * AbortController/AbortSignal, causing React Router's `new Request(url, { signal })`
 * to throw a TypeError in tests. Fall back without the foreign signal when needed.
 */
const NativeRequest = globalThis.Request;

if (typeof NativeRequest === "function") {
  class JsdomCompatibleRequest extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      try {
        super(input, init);
      } catch (error) {
        if (error instanceof TypeError && init?.signal) {
          const { signal: _foreignSignal, ...rest } = init;
          super(input, rest);
        } else {
          throw error;
        }
      }
    }
  }

  globalThis.Request = JsdomCompatibleRequest as typeof Request;
  if (typeof window !== "undefined") {
    window.Request = JsdomCompatibleRequest as typeof Request;
  }
}
