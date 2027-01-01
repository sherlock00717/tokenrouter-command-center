import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-[color,background-color,border-color,box-shadow,transform,opacity] duration-150 ease-[cubic-bezier(0.23,1,0.32,1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-45 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0 active:scale-[0.985]",
  {
    variants: {
      variant: {
        default:
          "bg-gradient-to-r from-rose-500 via-pink-500 to-violet-500 text-white shadow-[0_1px_0_0_rgba(255,255,255,0.22)_inset,0_8px_24px_-8px_rgba(236,72,153,0.65)] hover:from-rose-400 hover:via-pink-400 hover:to-violet-400 hover:shadow-[0_1px_0_0_rgba(255,255,255,0.3)_inset,0_10px_30px_-8px_rgba(236,72,153,0.8)]",
        destructive:
          "bg-gradient-to-b from-rose-400 to-rose-500 text-white shadow-[0_1px_0_0_rgba(255,255,255,0.25)_inset,0_8px_24px_-8px_rgba(244,63,94,0.65)] hover:from-rose-300 hover:to-rose-500",
        success:
          "bg-gradient-to-b from-emerald-400 to-emerald-500 text-emerald-950 shadow-[0_1px_0_0_rgba(255,255,255,0.3)_inset,0_8px_24px_-8px_rgba(16,185,129,0.6)] hover:from-emerald-300 hover:to-emerald-400",
        outline:
          "border border-white/[0.1] bg-white/[0.025] text-foreground shadow-inner-line hover:border-pink-400/40 hover:bg-white/[0.055] hover:text-white",
        secondary:
          "border border-white/[0.07] bg-secondary/70 text-secondary-foreground shadow-inner-line hover:border-white/[0.12] hover:bg-secondary",
        ghost:
          "text-muted-foreground hover:bg-white/[0.06] hover:text-foreground",
        link: "h-auto rounded-sm px-0 text-pink-300 underline-offset-4 hover:text-pink-200 hover:underline active:scale-100",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 gap-1.5 rounded-md px-3 text-xs [&_svg]:size-3.5",
        lg: "h-11 rounded-xl px-6 text-sm",
        icon: "h-9 w-9",
        "icon-sm": "h-8 w-8 rounded-md [&_svg]:size-3.5",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export type ButtonVariant = NonNullable<VariantProps<typeof buttonVariants>["variant"]>;
export type ButtonSize = NonNullable<VariantProps<typeof buttonVariants>["size"]>;

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  /** Render the single child element as the button (Radix Slot). */
  asChild?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, type, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    return (
      <Comp
        className={cn(buttonVariants({ variant, size }), className)}
        ref={ref}
        type={asChild ? undefined : (type ?? "button")}
        {...props}
      />
    );
  },
);
Button.displayName = "Button";

export { Button };
