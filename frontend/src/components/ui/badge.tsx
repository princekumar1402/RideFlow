import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-label-sm",
  {
    variants: {
      variant: {
        neutral: "bg-surface-subtle text-surface-on-subtle",
        primary: "bg-primary-container text-primary-on-container",
        success: "bg-success-container text-success-on-container",
        warning: "bg-warning-container text-warning-on-container",
        danger: "bg-danger-container text-danger-on-container",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant, className }))} {...props} />;
}
