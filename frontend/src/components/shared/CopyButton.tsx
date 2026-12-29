import * as React from "react";
import { Check, Copy } from "lucide-react";
import { toast } from "sonner";
import { Button, type ButtonProps } from "@/components/ui/button";
import { cn, copyText } from "@/lib/utils";

export interface CopyButtonProps
  extends Omit<ButtonProps, "value" | "onCopy" | "children"> {
  /** Text placed on the clipboard. Never logged or persisted. */
  value: string;
  /** Idle label. Defaults to "Copy". */
  label?: string;
  /** Success label shown for ~1.8s. Defaults to "Copied". */
  copiedLabel?: string;
  /** Render only the icon (square button with aria-label). */
  iconOnly?: boolean;
  /** Show a sonner toast on success/failure, or pass custom success text. */
  toast?: boolean | string;
  /** Called after each attempt; `ok` is false when clipboard access failed. */
  onCopy?: (ok: boolean) => void;
  /** Hide the text label but keep padding (e.g. "Copy key" with icon only). */
  hideLabel?: boolean;
}

/**
 * Clipboard button with a check-mark success state and legacy fallback.
 * Works over plain HTTP (loopback) where `navigator.clipboard` may be absent.
 */
export const CopyButton = React.forwardRef<HTMLButtonElement, CopyButtonProps>(
  (
    {
      value,
      label = "Copy",
      copiedLabel = "Copied",
      iconOnly = false,
      hideLabel = false,
      toast: toastProp = false,
      onCopy,
      variant = "outline",
      size,
      className,
      disabled,
      onClick,
      ...props
    },
    ref,
  ) => {
    const [copied, setCopied] = React.useState(false);
    const [failed, setFailed] = React.useState(false);
    const timerRef = React.useRef<number | null>(null);

    React.useEffect(() => {
      return () => {
        if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      };
    }, []);

    const handleClick = async (event: React.MouseEvent<HTMLButtonElement>) => {
      onClick?.(event);
      if (event.defaultPrevented) return;
      const ok = await copyText(value);
      onCopy?.(ok);
      if (ok) {
        setCopied(true);
        setFailed(false);
        if (toastProp) {
          toast.success(typeof toastProp === "string" ? toastProp : "Copied to clipboard");
        }
      } else {
        setCopied(false);
        setFailed(true);
        toast.error("Couldn't access the clipboard. Select and copy the text manually.");
      }
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => {
        setCopied(false);
        setFailed(false);
      }, 1800);
    };

    const resolvedSize = size ?? (iconOnly ? "icon-sm" : "sm");
    const resolvedLabel = copied ? copiedLabel : failed ? "Press Ctrl+C" : label;

    return (
      <Button
        ref={ref}
        type="button"
        variant={variant}
        size={resolvedSize}
        disabled={disabled}
        aria-label={iconOnly ? resolvedLabel : undefined}
        data-copied={copied ? "true" : undefined}
        className={cn(
          copied && "border-emerald-400/35 text-emerald-300 hover:border-emerald-400/40 hover:text-emerald-200",
          failed && "border-rose-400/35 text-rose-300",
          className,
        )}
        onClick={handleClick}
        {...props}
      >
        {copied ? (
          <Check className="text-emerald-400" aria-hidden="true" />
        ) : (
          <Copy aria-hidden="true" />
        )}
        {iconOnly || hideLabel ? null : <span>{resolvedLabel}</span>}
      </Button>
    );
  },
);
CopyButton.displayName = "CopyButton";

export default CopyButton;
