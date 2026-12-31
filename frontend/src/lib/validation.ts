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

export const forgotPasswordSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Email address is required.")
    .email("Enter a valid email address.")
    .transform((v) => v.toLowerCase()),
});

export type ForgotPasswordFormValues = z.infer<typeof forgotPasswordSchema>;

export const resetPasswordSchema = z
  .object({
    token: z
      .string()
      .trim()
      .min(1, "Reset token is required."),
    new_password: z
      .string()
      .min(
        REGISTER_PASSWORD_MIN_LENGTH,
        `Password must be at least ${REGISTER_PASSWORD_MIN_LENGTH} characters.`
      )
      .max(
        PASSWORD_MAX_LENGTH,
        `Password must not exceed ${PASSWORD_MAX_LENGTH} characters.`
      ),
    confirm_password: z.string().min(1, "Please confirm your new password."),
  })
  .refine((data) => data.new_password === data.confirm_password, {
    message: "Passwords do not match.",
    path: ["confirm_password"],
  });

export type ResetPasswordFormValues = z.infer<typeof resetPasswordSchema>;

export const changePasswordSchema = z
  .object({
    current_password: z
      .string()
      .min(1, "Current password is required.")
      .max(
        PASSWORD_MAX_LENGTH,
        `Password must not exceed ${PASSWORD_MAX_LENGTH} characters.`
      ),
    new_password: z
      .string()
      .min(
        REGISTER_PASSWORD_MIN_LENGTH,
        `Password must be at least ${REGISTER_PASSWORD_MIN_LENGTH} characters.`
      )
      .max(
        PASSWORD_MAX_LENGTH,
        `Password must not exceed ${PASSWORD_MAX_LENGTH} characters.`
      ),
    confirm_password: z.string().min(1, "Please confirm your new password."),
  })
  .refine((data) => data.new_password === data.confirm_password, {
    message: "Passwords do not match.",
    path: ["confirm_password"],
  })
  .refine((data) => data.new_password !== data.current_password, {
    message: "New password must be different from your current password.",
    path: ["new_password"],
  });

export type ChangePasswordFormValues = z.infer<typeof changePasswordSchema>;

export const verifyEmailSchema = z.object({
  token: z.string().trim().min(1, "Verification token is required."),
});

export type VerifyEmailFormValues = z.infer<typeof verifyEmailSchema>;

export const userIdentityFormSchema = z.object({
  full_name: z
    .string()
    .trim()
    .refine(
      (v) => v.length === 0 || (v.length >= 2 && v.length <= 100),
      "Full name must be between 2 and 100 characters."
    ),
});

export type UserIdentityFormValues = z.infer<typeof userIdentityFormSchema>;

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

export const rideBookingFormSchema = z
  .object({
    pickup_address: z
      .string()
      .trim()
      .min(3, "Pickup address must be at least 3 characters.")
      .max(255, "Pickup address must not exceed 255 characters."),
    pickup_latitude: z
      .number({ message: "Pickup latitude must be a valid number." })
      .finite("Pickup latitude must be finite.")
      .min(-90, "Pickup latitude must be between -90 and 90.")
      .max(90, "Pickup latitude must be between -90 and 90."),
    pickup_longitude: z
      .number({ message: "Pickup longitude must be a valid number." })
      .finite("Pickup longitude must be finite.")
      .min(-180, "Pickup longitude must be between -180 and 180.")
      .max(180, "Pickup longitude must be between -180 and 180."),
    dropoff_address: z
      .string()
      .trim()
      .min(3, "Destination address must be at least 3 characters.")
      .max(255, "Destination address must not exceed 255 characters."),
    dropoff_latitude: z
      .number({ message: "Destination latitude must be a valid number." })
      .finite("Destination latitude must be finite.")
      .min(-90, "Destination latitude must be between -90 and 90.")
      .max(90, "Destination latitude must be between -90 and 90."),
    dropoff_longitude: z
      .number({ message: "Destination longitude must be a valid number." })
      .finite("Destination longitude must be finite.")
      .min(-180, "Destination longitude must be between -180 and 180.")
      .max(180, "Destination longitude must be between -180 and 180."),
    ride_type: z.enum(["standard", "premium", "xl"]),
    passenger_count: z
      .number({ message: "Passenger count must be a whole number." })
      .int("Passenger count must be a whole number.")
      .min(1, "Passenger count must be between 1 and 6.")
      .max(6, "Passenger count must be between 1 and 6."),
  })
  .superRefine((data, ctx) => {
    const maxSeats = data.ride_type === "xl" ? 6 : 4;
    if (data.passenger_count > maxSeats) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["passenger_count"],
        message: `Ride type '${data.ride_type}' supports at most ${maxSeats} passengers.`,
      });
    }
    if (
      data.pickup_latitude === data.dropoff_latitude &&
      data.pickup_longitude === data.dropoff_longitude
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["dropoff_latitude"],
        message: "Pickup and drop-off coordinates cannot be identical.",
      });
    }
  });

export type RideBookingFormValues = z.infer<typeof rideBookingFormSchema>;

export const notificationPreferencesUpdateSchema = z.object({
  preferences: z
    .array(
      z.object({
        category: z.enum([
          "trip",
          "dispatch",
          "payment",
          "payout",
          "admin_alert",
        ]),
        channel: z.enum(["in_app", "email"]),
        enabled: z.boolean(),
      })
    )
    .min(1, "Select at least one preference to update.")
    .max(20, "Cannot update more than 20 preferences at once."),
});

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


export const MAX_SAVED_PLACES_PER_USER = 20;

export const savedPlaceFormSchema = z.object({
  place_type: z.enum(["home", "work", "custom"]),
  label: z
    .string()
    .trim()
    .min(1, "Label is required.")
    .max(60, "Label must not exceed 60 characters."),
  address: z
    .string()
    .trim()
    .min(3, "Address must be at least 3 characters.")
    .max(255, "Address must not exceed 255 characters."),
  landmark: z
    .string()
    .trim()
    .max(120, "Landmark must not exceed 120 characters."),
  latitude: z
    .number({ message: "Latitude must be a valid number." })
    .finite("Latitude must be finite.")
    .min(-90, "Latitude must be between -90 and 90.")
    .max(90, "Latitude must be between -90 and 90."),
  longitude: z
    .number({ message: "Longitude must be a valid number." })
    .finite("Longitude must be finite.")
    .min(-180, "Longitude must be between -180 and 180.")
    .max(180, "Longitude must be between -180 and 180."),
});

export type SavedPlaceFormValues = z.infer<typeof savedPlaceFormSchema>;
