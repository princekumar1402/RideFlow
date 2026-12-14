import { z } from "zod";

const E164_PHONE_REGEX = /^\+[1-9]\d{6,14}$/;
const LICENSE_NUMBER_REGEX = /^[A-Z0-9-]{4,50}$/;
const COUNTRY_ISO2_REGEX = /^[A-Z]{2}$/;
const REGISTRATION_REGEX = /^(?=.*[A-Z0-9])[A-Z0-9-]{3,20}$/;
const VIN_ISO3779_REGEX = /^[A-HJ-NPR-Z0-9]{17}$/;

const maxVehicleYear = new Date().getUTCFullYear() + 1;

export const driverProfileFormSchema = z.object({
  full_name: z
    .string()
    .trim()
    .min(2, "Full name must be at least 2 characters.")
    .max(100, "Full name cannot exceed 100 characters."),
  phone_number: z
    .string()
    .trim()
    .regex(
      E164_PHONE_REGEX,
      "Phone number must be in E.164 format (e.g. +919845012345).",
    ),
  license_number: z
    .string()
    .trim()
    .transform((v) => v.toUpperCase().replace(/\s+/g, ""))
    .refine(
      (v) => LICENSE_NUMBER_REGEX.test(v),
      "License number must be 4-50 alphanumeric or hyphen characters.",
    ),
  license_state: z
    .string()
    .trim()
    .transform((v) => (v === "" ? "" : v.toUpperCase()))
    .refine(
      (v) => v === "" || (v.length >= 2 && v.length <= 64),
      "License state must be 2-64 characters when provided.",
    ),
  license_country: z
    .string()
    .trim()
    .transform((v) => v.toUpperCase())
    .refine(
      (v) => COUNTRY_ISO2_REGEX.test(v),
      "License country must be a 2-letter ISO code (e.g. IN, US).",
    ),
  license_expiry_date: z
    .string()
    .trim()
    .refine((v) => /^\d{4}-\d{2}-\d{2}$/.test(v), "Enter a valid YYYY-MM-DD expiry date.")
    .refine((v) => {
      const today = new Date().toISOString().slice(0, 10);
      return v > today;
    }, "License expiry date must be in the future."),
  city: z
    .string()
    .trim()
    .min(2, "City must be at least 2 characters.")
    .max(80, "City cannot exceed 80 characters."),
  service_area: z
    .string()
    .trim()
    .max(100, "Service area cannot exceed 100 characters."),
});

export type DriverProfileFormValues = z.infer<typeof driverProfileFormSchema>;

export const vehicleFormSchema = z.object({
  make: z
    .string()
    .trim()
    .min(2, "Make must be at least 2 characters.")
    .max(50, "Make cannot exceed 50 characters."),
  model: z
    .string()
    .trim()
    .min(2, "Model must be at least 2 characters.")
    .max(50, "Model cannot exceed 50 characters."),
  year: z.coerce
    .number({ invalid_type_error: "Year must be a number." })
    .int("Year must be a whole number.")
    .min(1995, "Year must be 1995 or newer.")
    .max(maxVehicleYear, `Year cannot exceed ${maxVehicleYear}.`),
  color: z
    .string()
    .trim()
    .min(2, "Color must be at least 2 characters.")
    .max(30, "Color cannot exceed 30 characters."),
  vehicle_type: z.enum(["sedan", "hatchback", "suv", "van"]),
  registration_number: z
    .string()
    .trim()
    .transform((v) => v.toUpperCase().replace(/\s+/g, ""))
    .refine(
      (v) => REGISTRATION_REGEX.test(v),
      "Registration number must be 3-20 uppercase alphanumeric or hyphen characters.",
    ),
  seating_capacity: z.coerce
    .number({ invalid_type_error: "Seating capacity must be a number." })
    .int("Seating capacity must be a whole number.")
    .min(1, "Seating capacity must be at least 1.")
    .max(8, "Seating capacity cannot exceed 8."),
  vin: z
    .string()
    .trim()
    .transform((v) => (v === "" ? "" : v.toUpperCase()))
    .refine(
      (v) => v === "" || VIN_ISO3779_REGEX.test(v),
      "VIN must be 17 ISO 3779 characters (excluding I, O, Q).",
    ),
});

export type VehicleFormValues = z.infer<typeof vehicleFormSchema>;

export const payoutMethodCreateSchema = z.object({
  method_type: z.enum(["bank_account", "upi"]),
  masked_account: z
    .string()
    .trim()
    .min(4, "Masked account / UPI handle must be at least 4 characters.")
    .max(64, "Masked account cannot exceed 64 characters."),
  account_holder_name: z
    .string()
    .trim()
    .min(2, "Account holder name must be at least 2 characters.")
    .max(100, "Account holder name cannot exceed 100 characters."),
  is_primary: z.boolean().default(false),
});

export type PayoutMethodFormValues = z.infer<typeof payoutMethodCreateSchema>;

export function parseInrToPaise(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(trimmed)) {
    return null;
  }
  const [wholePart, fracPart = ""] = trimmed.split(".");
  const whole = Number(wholePart);
  const paiseFraction = Number(fracPart.padEnd(2, "0"));
  const totalPaise = whole * 100 + paiseFraction;
  if (!Number.isSafeInteger(totalPaise) || totalPaise <= 0) {
    return null;
  }
  return totalPaise;
}

export const payoutRequestSchema = z.object({
  amount_inr: z
    .string()
    .trim()
    .min(1, "Enter a valid payout amount in INR.")
    .refine(
      (val) => /^\d+(?:\.\d{1,2})?$/.test(val),
      "Enter a positive amount with at most 2 decimal places.",
    )
    .refine(
      (val) => parseInrToPaise(val) !== null,
      "Amount must be greater than ₹0.00.",
    ),
  payout_method_id: z.string().trim().optional(),
});

export type PayoutRequestFormValues = z.infer<typeof payoutRequestSchema>;
