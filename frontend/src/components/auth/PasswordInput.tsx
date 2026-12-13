import { forwardRef, useState } from "react";
import { Eye, EyeOff, Lock } from "lucide-react";
import { cn } from "@/lib/utils";

export interface PasswordInputProps
  extends React.InputHTMLAttributes<HTMLInputElement> {
  showLeadingIcon?: boolean;
  error?: string;
}

export const PasswordInput = forwardRef<HTMLInputElement, PasswordInputProps>(
  ({ className, showLeadingIcon = false, error, ...props }, ref) => {
    const [visible, setVisible] = useState(false);

    return (
      <div className="relative flex items-center">
        {showLeadingIcon ? (
          <Lock
            className="pointer-events-none absolute left-3 h-[18px] w-[18px] text-secondary-text"
            aria-hidden="true"
          />
        ) : null}
        <input
          ref={ref}
          type={visible ? "text" : "password"}
          aria-invalid={error ? "true" : undefined}
          className={cn(
            "w-full rounded border bg-surface py-2.5 pr-10 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
            showLeadingIcon ? "pl-9" : "pl-3",
            error
              ? "border-danger focus:border-danger focus:ring-danger-container"
              : "border-border focus:border-primary focus:ring-primary-container",
            className
          )}
          {...props}
        />
        <button
          type="button"
          aria-label="Toggle password visibility"
          aria-pressed={visible}
          onClick={() => setVisible((prev) => !prev)}
          className="absolute right-2.5 rounded p-1 text-secondary-text transition-colors duration-state hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          {visible ? (
            <EyeOff className="h-[18px] w-[18px]" aria-hidden="true" />
          ) : (
            <Eye className="h-[18px] w-[18px]" aria-hidden="true" />
          )}
        </button>
      </div>
    );
  }
);
PasswordInput.displayName = "PasswordInput";
