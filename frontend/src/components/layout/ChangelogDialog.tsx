import * as React from "react";
import { Check, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { updateApi } from "@/lib/api";
import type { UpdateChangelog } from "@/lib/types";

/**
 * Shows the changelog from the last successful update one time. The server
 * keeps the pending record across restarts; dismissing it clears the record so
 * it never shows again.
 */
export function ChangelogDialog() {
  const [changelog, setChangelog] = React.useState<UpdateChangelog | null>(null);
  const acknowledging = React.useRef(false);

  React.useEffect(() => {
    const controller = new AbortController();
    updateApi
      .changelog(controller.signal)
      .then((response) => {
        if (!controller.signal.aborted && response.changelog) {
          setChangelog(response.changelog);
        }
      })
      .catch(() => {
        /* A missing changelog must never block the console. */
      });
    return () => controller.abort();
  }, []);

  const acknowledge = React.useCallback(() => {
    if (acknowledging.current) return;
    acknowledging.current = true;
    setChangelog(null);
    void updateApi.ackChangelog().catch(() => {
      acknowledging.current = false;
    });
  }, []);

  const items =
    changelog && changelog.changes.length > 0
      ? changelog.changes
      : (changelog?.commits ?? []).map((commit) => `${commit.commit} ${commit.subject}`);

  return (
    <Dialog
      open={changelog !== null}
      onOpenChange={(open) => {
        if (!open) acknowledge();
      }}
    >
      {changelog ? (
        <DialogContent
          showCloseButton={false}
          className="max-w-md gap-0 overflow-hidden !rounded-xl !border-white/[0.08] !bg-[#11141c] p-0 shadow-[0_24px_70px_-20px_rgba(0,0,0,0.9)]"
        >
          <div className="space-y-4 p-6">
            <DialogHeader className="pr-0">
              <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-lg border border-pink-400/20 bg-pink-500/10 text-pink-300">
                <Sparkles className="h-4 w-4" aria-hidden="true" />
              </div>
              <DialogTitle className="text-[18px]">
                What&apos;s new in v{changelog.version}
              </DialogTitle>
              <DialogDescription>
                TokenRouter Command Center was updated. Here is what changed.
              </DialogDescription>
            </DialogHeader>

            <ul className="space-y-2.5">
              {items.length > 0 ? (
                items.map((change, index) => (
                  <li key={`${index}-${change}`} className="flex items-start gap-2.5 text-[12.5px] leading-relaxed text-slate-200">
                    <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-pink-500/10 text-pink-300">
                      <Check className="h-3 w-3" aria-hidden="true" />
                    </span>
                    <span>{change}</span>
                  </li>
                ))
              ) : (
                <li className="text-[12.5px] leading-relaxed text-muted-foreground">
                  The app now runs the latest commit from the git remote.
                </li>
              )}
            </ul>
          </div>

          <DialogFooter className="flex-row items-center justify-between gap-3 border-t border-white/[0.06] px-6 py-4">
            <p className="font-mono text-[10.5px] text-muted-foreground/70">
              {changelog.from_commit && changelog.to_commit
                ? `${changelog.from_commit} → ${changelog.to_commit}`
                : ""}
            </p>
            <Button type="button" size="sm" onClick={acknowledge}>
              Got it
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

export default ChangelogDialog;
