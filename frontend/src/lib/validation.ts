import axios from "axios";
import { z } from "zod";
import type { ApiErrorDetail } from "@/types/common";

/**
 * Matches backend E164_PHONE_RE (`^\+[1-9]\d{6,14}$`).
 */
export const E164_PHONE_REGEX = /^\+[1-9]\d{6,14}$/;

export const LOGIN_PASSWORD_MIN_LENGTH = 6;
export const REGISTER_PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 128;

export const loginSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Email address is required.")
    .email("Enter a valid email address.")
    .transform((v) => v.toLowerCase()),
  password: z
    .string()
    .min(
      LOGIN_PASSWORD_MIN_LENGTH,
      `Password must be at least ${LOGIN_PASSWORD_MIN_LENGTH} characters.`
    )
    .max(
      PASSWORD_MAX_LENGTH,
      `Password must not exceed ${PASSWORD_MAX_LENGTH} characters.`
    ),
});

export type LoginFormValues = z.infer<typeof loginSchema>;

export const registerSchema = z.object({
  role: z.enum(["passenger", "driver"]),
  full_name: z
    .string()
    .trim()
    .min(2, "Full name must be at least 2 characters.")
    .max(100, "Full name must not exceed 100 characters."),
  phone_number: z
    .string()
    .trim()
    .regex(
      E164_PHONE_REGEX,
      "Phone number must be in E.164 format (e.g. +919845012345)."
    ),
  email: z
    .string()
    .trim()
    .min(1, "Email address is required.")
    .email("Enter a valid email address.")
    .transform((v) => v.toLowerCase()),
  password: z
    .string()
    .min(
      REGISTER_PASSWORD_MIN_LENGTH,
      `Password must be at least ${REGISTER_PASSWORD_MIN_LENGTH} characters.`
    )
    .max(
      PASSWORD_MAX_LENGTH,
      `Password must not exceed ${PASSWORD_MAX_LENGTH} characters.`
    ),
});

export type RegisterFormValues = z.infer<typeof registerSchema>;

export const profileCompletionSchema = z.object({
  full_name: registerSchema.shape.full_name,
  phone_number: registerSchema.shape.phone_number,
});

export type ProfileCompletionFormValues = z.infer<typeof profileCompletionSchema>;

export function emptyToNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed.length === 0 ? null : trimmed;
}

export const passengerProfileFormSchema = z.object({
  full_name: z
    .string()
    .trim()
    .min(2, "Full name must be at least 2 characters.")
    .max(100, "Full name must not exceed 100 characters."),
  phone_number: z
    .string()
    .trim()
    .refine(
      (v) => v.length === 0 || E164_PHONE_REGEX.test(v),
      "Phone number must be in E.164 format (e.g. +919845012345)."
    ),
  emergency_contact_name: z
    .string()
    .trim()
    .refine(
      (v) => v.length === 0 || (v.length >= 2 && v.length <= 100),
      "Emergency contact name must be between 2 and 100 characters."
    ),
  emergency_contact_phone: z
    .string()
    .trim()
    .refine(
      (v) => v.length === 0 || E164_PHONE_REGEX.test(v),
      "Emergency contact phone must be in E.164 format (e.g. +919845012345)."
    ),
  default_pickup_notes: z
    .string()
    .trim()
    .max(255, "Pickup notes must not exceed 255 characters."),
});

export type PassengerProfileFormValues = z.infer<
  typeof passengerProfileFormSchema
>;

export function extractApiErrorMessage(
  error: unknown,
  fallback = "An unexpected error occurred. Please try again."
): string {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as Partial<ApiErrorDetail> | undefined;
    if (typeof data?.detail === "string" && data.detail.trim().length > 0) {
      return data.detail;
    }
    if (Array.isArray(data?.detail) && data.detail.length > 0) {
      const messages = data.detail
        .map((item) => item.msg)
        .filter((msg): msg is string => typeof msg === "string" && msg.length > 0);
      if (messages.length > 0) {
        return messages.join(" ");
      }
    }
    if (!error.response) {
      return "Unable to reach the RideFlow server. Please check your connection.";
    }
  }

  if (error instanceof Error && error.message.trim().length > 0) {
    return error.message;
  }

  return fallback;
}
