import * as React from "react";
import { KeyRound, Loader2, ShieldCheck, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { authApi } from "@/lib/api";
import type { RotateGatewayKeyResult } from "@/lib/types";
import { getErrorMessage } from "@/lib/utils";

export function GatewayKeyCard() {
  const [currentKey, setCurrentKey] = React.useState("");
  const [newKey, setNewKey] = React.useState("");
  const [confirmKey, setConfirmKey] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<RotateGatewayKeyResult | null>(null);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!currentKey) {
      setError("Enter the current key.");
      return;
    }
    if (newKey.length < 4) {
      setError("Use at least 4 characters for the new key.");
      return;
    }
    if (/\s/.test(newKey)) {
      setError("The new key must not contain spaces.");
      return;
    }
    if (newKey === currentKey) {
      setError("The new key must be different from the current key.");
      return;
    }
    if (newKey !== confirmKey) {
      setError("The new key and the confirmation do not match.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const next = await authApi.rotateKey(currentKey, newKey);
      setResult(next);
      setCurrentKey("");
      setNewKey("");
      setConfirmKey("");
      toast.success("Key changed", { description: "Gateway clients must use the new key now." });
    } catch (err) {
      setError(getErrorMessage(err, "Could not change the key."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-[13px]">
          <KeyRound className="h-4 w-4 text-cyan-300" />
          Login and gateway key
        </CardTitle>
        <p className="mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
          This key unlocks the console and signs gateway clients. A change works at once and needs no restart. The new
          key is saved to the local key file with private permissions.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {result ? (
          <div
            role="status"
            className="rounded-xl border border-amber-400/25 bg-amber-400/[0.06] px-3.5 py-3 text-amber-100"
          >
            <p className="flex items-center gap-2 text-[12.5px] font-semibold">
              <TriangleAlert className="h-4 w-4 shrink-0 text-amber-300" />
              Gateway clients must use the new key now.
            </p>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-[11.5px] leading-relaxed text-amber-100/85">
              <li>The old key no longer works for the console login or the gateway.</li>
              <li>
                Set <code className="font-mono">Authorization: Bearer &lt;new key&gt;</code> in Hermes and every
                OpenAI-compatible client before the next request.
              </li>
              <li>
                Use the new key on the login screen in a new browser.
                {result.sessions_revoked > 0
                  ? ` ${result.sessions_revoked} other signed-in browser${result.sessions_revoked === 1 ? " was" : "s were"} signed out.`
                  : " This browser stays signed in."}
              </li>
            </ul>
            <p className="mt-2 text-[11px] text-amber-100/70">
              Changed at {new Date(result.rotated_at * 1000).toLocaleTimeString()}. This page does not show the new key
              again.
            </p>
          </div>
        ) : null}

        <form className="space-y-3" onSubmit={(event) => void handleSubmit(event)} noValidate>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="key-current">Current key</Label>
              <Input
                id="key-current"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={currentKey}
                onChange={(event) => setCurrentKey(event.target.value)}
                disabled={busy}
                aria-invalid={error !== null && !currentKey ? true : undefined}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="key-new">New key</Label>
              <Input
                id="key-new"
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                value={newKey}
                onChange={(event) => setNewKey(event.target.value)}
                disabled={busy}
                aria-describedby="key-new-hint"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="key-confirm">Confirm new key</Label>
              <Input
                id="key-confirm"
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                value={confirmKey}
                onChange={(event) => setConfirmKey(event.target.value)}
                disabled={busy}
                aria-describedby="key-new-hint"
              />
            </div>
          </div>
          <p id="key-new-hint" className="text-[11px] leading-relaxed text-muted-foreground">
            Use at least 16 characters and no spaces. A long random key is harder to guess. Save the new key in a safe
            place before you change it, because gateway clients need it.
          </p>

          {error ? (
            <p
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-rose-400/25 bg-rose-500/[0.07] px-3 py-2 text-[11.5px] text-rose-200"
            >
              <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" />
              {error}
            </p>
          ) : null}

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground/80">
              <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400/80" />
              Other signed-in browsers are signed out. This browser stays signed in. The key is never shown in this
              form again.
            </p>
            <Button type="submit" disabled={busy || !currentKey || !newKey || !confirmKey} className="shrink-0">
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <KeyRound className="h-3.5 w-3.5" />}
              {busy ? "Changing key…" : "Change key"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
