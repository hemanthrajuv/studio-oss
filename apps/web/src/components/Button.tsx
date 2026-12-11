// SPDX-License-Identifier: AGPL-3.0-or-later
import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant = "default" | "primary" | "stamp" | "quiet" | "danger";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: "default" | "small";
  busy?: boolean;
}

export function buttonClass(variant: ButtonVariant = "default", size: "default" | "small" = "default", extra?: string) {
  return ["btn", variant !== "default" && variant, size === "small" && "small", extra].filter(Boolean).join(" ");
}

export function Button({ variant = "default", size = "default", busy, className, disabled, type = "button", children, ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={buttonClass(variant, size, className)}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {children}
    </button>
  );
}
