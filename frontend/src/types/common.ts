export type UserRole = "passenger" | "driver" | "admin";

export interface ApiErrorDetail {
  detail: string | Array<{ loc: Array<string | number>; msg: string; type: string }>;
}

export interface FoundationStatus {
  service: string;
  status: "ready";
  apiBaseUrl: string;
  wsBaseUrl: string;
}
