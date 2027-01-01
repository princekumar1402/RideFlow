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
            className="pointer-events-none absolute left-3.5 h-[18px] w-[18px] text-neutral-400"
            aria-hidden="true"
          />
        ) : null}
        <input
          ref={ref}
          type={visible ? "text" : "password"}
          aria-invalid={error ? "true" : undefined}
          className={cn(
            "h-11 w-full rounded-xl border bg-neutral-50 pr-11 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:bg-white focus:outline-none focus:ring-2",
            showLeadingIcon ? "pl-10" : "pl-3.5",
            error
              ? "border-red-500 focus:border-red-500 focus:ring-red-200"
              : "border-neutral-300 focus:border-[#111827] focus:ring-[#FACC15]",
            className
          )}
          {...props}
        />
        <button
          type="button"
          aria-label="Toggle password visibility"
          aria-pressed={visible}
          onClick={() => setVisible((prev) => !prev)}
          className="absolute right-2.5 rounded-lg p-1.5 text-neutral-500 transition-colors hover:bg-neutral-100 hover:text-[#111827] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]"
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
