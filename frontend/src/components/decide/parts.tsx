// The small parts every piece of the view shares: a key as it is drawn on the
// keyboard, the sign of a mark, and the buttons that name their key.

import type { ReactNode } from "react";

import type { Mark } from "@/lib/decide/types";
import { cn } from "@/lib/utils";

export function Keycap({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        "inline-flex h-[22px] min-w-[22px] flex-shrink-0 items-center justify-center rounded-[5px]",
        "border border-b-2 border-ink-hairline bg-white px-1.5 font-mono text-[12px] font-semibold",
        "leading-none text-ink",
        className
      )}
    >
      {children}
    </kbd>
  );
}

const SIGNS = {
  check: <path d="M2 7.5 5.5 11 12 3.5" />,
  cross: (
    <>
      <circle cx="7" cy="7" r="5.6" strokeWidth="1.6" />
      <path d="m5 5 4 4m0-4-4 4" strokeWidth="1.6" />
    </>
  ),
  flag: <path d="M3 13V1.5M3 2h8l-2 2.8L11 7.6H3" strokeWidth="1.5" />,
  clock: (
    <>
      <circle cx="7" cy="7" r="5.6" strokeWidth="1.5" />
      <path d="M7 3.8V7l2.2 1.6" strokeWidth="1.5" />
    </>
  ),
  back: <path d="M8.5 3 4.5 7l4 4" strokeWidth="1.6" />,
  look: (
    <>
      <circle cx="6" cy="6" r="4.2" strokeWidth="1.8" />
      <path d="M9.2 9.2 12.6 12.6" strokeWidth="1.8" />
    </>
  ),
  many: <path d="M2 2h4v4H2zM8 2h4v4H8zM2 8h4v4H2zM8 8h4v4H8z" strokeWidth="1.5" />,
  lock: (
    <>
      <path d="M4.5 6V4.5a2.5 2.5 0 0 1 5 0V6" strokeWidth="1.5" />
      <rect x="2.75" y="6" width="8.5" height="6.5" rx="1" className="fill-current" stroke="none" />
    </>
  ),
} as const;

/** The signs of the view, drawn in the colour of the text around them. */
export function Sign({ of, className }: { of: keyof typeof SIGNS; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 14 14"
      className={cn(
        "h-3.5 w-3.5 flex-shrink-0 fill-none stroke-current stroke-2",
        "[stroke-linecap:round] [stroke-linejoin:round]",
        className
      )}
    >
      {SIGNS[of]}
    </svg>
  );
}

/** Where the cursor is. */
export function Caret({ className }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 8 12"
      className={cn("-mr-0.5 h-3 w-2 flex-shrink-0 fill-current", className)}
    >
      <path d="M0 0l8 6-8 6z" />
    </svg>
  );
}

/** A check or a cross in a circle: a shape next to every colour, so grey shows
 *  the mark too. */
export function MarkSign({ mark, className }: { mark: Mark; className?: string }) {
  return mark === "keep" ? (
    <Sign of="check" className={cn("text-dec-keep-ink", className)} />
  ) : (
    <Sign of="cross" className={className} />
  );
}

const TONES = {
  plain: "border-[#d8c9ae] bg-white text-ink hover:bg-panel-hover",
  primary: "border-warm bg-warm text-white hover:bg-warm-hover",
  armed: "border-danger-warm bg-danger-warm text-white",
  quiet: "border-transparent bg-transparent text-ink hover:bg-panel-hover",
} as const;

interface KeyButtonProps {
  /** The key that does the same. */
  cap: ReactNode;
  tone?: keyof typeof TONES;
  disabled?: boolean;
  onClick: () => void;
  className?: string;
  "data-testid": string;
  children: ReactNode;
}

export function KeyButton({
  cap,
  tone = "plain",
  disabled = false,
  className,
  children,
  ...rest
}: KeyButtonProps) {
  const isStrong = tone === "primary" || tone === "armed";
  return (
    <button
      type="button"
      disabled={disabled}
      {...rest}
      className={cn(
        "inline-flex h-11 min-w-0 items-center gap-2 rounded-[8px] border px-3 text-left text-[14px] leading-tight",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm focus-visible:ring-offset-2",
        disabled ? "border-group-line bg-transparent text-ink-muted" : TONES[tone],
        isStrong && "pr-4 font-semibold",
        className
      )}
    >
      <Keycap>{cap}</Keycap>
      {tone === "armed" && <MarkSign mark="delete" />}
      <span>{children}</span>
    </button>
  );
}
