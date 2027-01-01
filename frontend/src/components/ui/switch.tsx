import * as React from "react";
import * as SwitchPrimitives from "@radix-ui/react-switch";
import { cn } from "@/lib/utils";

const Switch = React.forwardRef<
  React.ElementRef<typeof SwitchPrimitives.Root>,
  React.ComponentPropsWithoutRef<typeof SwitchPrimitives.Root>
>(({ className, ...props }, ref) => (
  <SwitchPrimitives.Root
    className={cn(
      "peer inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border border-white/[0.08] bg-white/[0.1] p-[2px] shadow-[inset_0_1px_2px_rgba(0,0,0,0.4)] transition-all duration-200",
      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pink-400/45 focus-visible:ring-offset-2 focus-visible:ring-offset-background",
      "disabled:cursor-not-allowed disabled:opacity-45",
      "data-[state=checked]:border-pink-300/40 data-[state=checked]:bg-pink-400 data-[state=checked]:shadow-[0_0_16px_-2px_rgba(236,72,153,0.65)]",
      className,
    )}
    {...props}
    ref={ref}
  >
    <SwitchPrimitives.Thumb
      className={cn(
        "pointer-events-none block h-4 w-4 rounded-full bg-slate-200 shadow-[0_1px_3px_rgba(0,0,0,0.5)] ring-0 transition-transform duration-200",
        "data-[state=checked]:translate-x-4 data-[state=checked]:bg-slate-950",
        "data-[state=unchecked]:translate-x-0",
      )}
    />
  </SwitchPrimitives.Root>
));
Switch.displayName = SwitchPrimitives.Root.displayName;

export { Switch };
