import { z } from "zod";

export const adminReasonSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(5, "Reason must be at least 5 characters.")
    .max(500, "Reason cannot exceed 500 characters."),
});

export type AdminReasonFormValues = z.infer<typeof adminReasonSchema>;

export const adminOptionalReasonSchema = z.object({
  reason: z
    .string()
    .trim()
    .max(500, "Reason cannot exceed 500 characters.")
    .optional(),
});

export type AdminOptionalReasonFormValues = z.infer<
  typeof adminOptionalReasonSchema
>;

export const adminFinancialReasonSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(10, "Reason must be at least 10 characters.")
    .max(500, "Reason cannot exceed 500 characters."),
});

export type AdminFinancialReasonFormValues = z.infer<
  typeof adminFinancialReasonSchema
>;
