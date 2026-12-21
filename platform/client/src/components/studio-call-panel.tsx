import { useEffect, useState, type FormEvent } from "react";
import { Hand, Loader2, Megaphone, PhoneCall, Sparkles, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  formatTimestamp,
  sessionIsFinal,
  v3Fetch,
  type SessionAnalysis,
  type SessionDetail,
} from "@/components/v3-api";
import { SPEAK_MAX_BYTES, utf8ByteLength } from "@/lib/v3-contract";

type SessionAction = "speak" | "interrupt" | "stop";

const ACTION_TEXT: Record<SessionAction, { done: string; failed: string }> = {
  speak: { done: "Line sent to the agent.", failed: "Could not send the line." },
  interrupt: { done: "Agent interrupted.", failed: "Could not interrupt the agent." },
  stop: { done: "Ending session...", failed: "Could not end the session." },
};

export function SessionAnalysisView({
  analysis,
  final,
}: {
  analysis?: SessionAnalysis | null;
  final: boolean;
}) {
  if (!analysis) {
    return (
      <p className="text-muted-foreground flex items-center gap-2 text-sm">
        <Sparkles className="size-4" />
        {final
          ? "No analysis was returned for this session."
          : "Analysis appears after the call ends, for variables marked extract."}
      </p>
    );
  }
  if (analysis.status !== "completed") {
    return (
      <p className="text-muted-foreground flex items-center gap-2 text-sm">
        {analysis.status === "pending" && <Loader2 className="size-4 animate-spin" />}
        Analysis {analysis.status || "pending"}
        {analysis.skip_reason ? ` (${analysis.skip_reason.replaceAll("_", " ")})` : ""}
        {analysis.error ? `: ${analysis.error}` : "."}
      </p>
    );
  }
  const entries = Object.entries(analysis.result || {});
  if (entries.length === 0) {
    return <p className="text-muted-foreground text-sm">Analysis completed with no extracted values.</p>;
  }
  return (
    <dl className="grid gap-2 sm:grid-cols-2">
      {entries.map(([key, value]) => (
        <div key={key} className="rounded-lg border border-border bg-muted/20 px-3 py-2">
          <dt className="text-muted-foreground font-mono text-[11px]">{key}</dt>
          <dd className="mt-1 text-sm leading-relaxed">
            {typeof value === "string" ? value : JSON.stringify(value)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function StudioCallPanel({
  agentSessionId,
  calleeE164,
  onCompleteChange,
}: {
  agentSessionId: string;
  calleeE164: string;
  onCompleteChange?: (complete: boolean) => void;
}) {
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [speakText, setSpeakText] = useState("");
  const [action, setAction] = useState<SessionAction | null>(null);
  const [endRequested, setEndRequested] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    async function poll() {
      try {
        const next = await v3Fetch<SessionDetail>(
          `sessions/${encodeURIComponent(agentSessionId)}`,
        );
        if (cancelled) return;
        setDetail(next);
        setError(null);
        const final = sessionIsFinal(next.status);
        onCompleteChange?.(final);
        // Keep polling after the call ends until post-call analysis settles.
        const analysisPending =
          !next.analysis || next.analysis.status === "pending";
        if (!final || analysisPending) {
          timer = window.setTimeout(poll, final ? 4000 : 2000);
        }
      } catch (pollError) {
        if (cancelled) return;
        setError(
          pollError instanceof Error ? pollError.message : "Could not load session status.",
        );
        timer = window.setTimeout(poll, 4000);
      }
    }

    void poll();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [agentSessionId, onCompleteChange]);

  const final = sessionIsFinal(detail?.status);
  const status = (detail?.status || "starting").toLowerCase();
  const canEnd = Boolean(detail) && !final && status !== "stopping" && !endRequested;
  const speakBytes = utf8ByteLength(speakText);
  const canSpeak = action === null && speakText.trim() !== "" && speakBytes <= SPEAK_MAX_BYTES;

  async function runAction(name: SessionAction, body?: Record<string, unknown>) {
    setAction(name);
    setNotice(null);
    try {
      await v3Fetch(`sessions/${encodeURIComponent(agentSessionId)}/${name}`, {
        method: "POST",
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
      if (name === "speak") setSpeakText("");
      // The status poll reports when the session has stopped.
      if (name === "stop") setEndRequested(true);
      setNotice({ kind: "success", text: ACTION_TEXT[name].done });
    } catch (actionError) {
      setNotice({
        kind: "error",
        text: actionError instanceof Error ? actionError.message : ACTION_TEXT[name].failed,
      });
    } finally {
      setAction(null);
    }
  }

  function submitSpeak(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSpeak) return;
    void runAction("speak", { text: speakText, if_busy: "queue" });
  }

  return (
    <Card className="overflow-hidden border-border/80 shadow-lg">
      <CardHeader className="border-border/80 border-b bg-card/80">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2 text-lg">
              <PhoneCall className="size-4 text-accent" /> Agent session
            </CardTitle>
            <CardDescription>
              {detail?.agent_name || "Saved agent"} to {calleeE164}
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {canEnd && (
              <Button
                type="button"
                size="sm"
                variant="destructive"
                aria-label="End session"
                disabled={action !== null}
                onClick={() => void runAction("stop")}
              >
                {action === "stop" ? <Loader2 className="animate-spin" /> : <X />} End session
              </Button>
            )}
            <Badge variant={final ? "muted" : "success"} className="capitalize">
              {status}
            </Badge>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 pt-4">
        <div className="text-muted-foreground grid gap-1 text-xs sm:grid-cols-2">
          <span>Session: <code className="text-foreground">{agentSessionId}</code></span>
          {detail?.start_ts != null && <span>Started: {formatTimestamp(detail.start_ts)}</span>}
          {detail?.stop_ts != null && <span>Stopped: {formatTimestamp(detail.stop_ts)}</span>}
          {detail?.message && <span className="sm:col-span-2">Message: {detail.message}</span>}
          {detail?.failure && (
            <span className="text-red-400 sm:col-span-2">
              Failure: {detail.failure.message} ({detail.failure.code}
              {detail.failure.provider ? `, ${detail.failure.provider}` : ""})
            </span>
          )}
        </div>
        {error && <p className="text-amber-400 text-xs">{error} Retrying...</p>}
        {notice && !(final && notice.text === ACTION_TEXT.stop.done) && (
          <p
            role={notice.kind === "error" ? "alert" : "status"}
            className={notice.kind === "error" ? "text-red-400 text-xs" : "text-muted-foreground text-xs"}
          >
            {notice.text}
          </p>
        )}
        {status === "running" && !endRequested && (
          <form className="space-y-2" onSubmit={submitSpeak}>
            <p className="text-sm font-medium">Live controls</p>
            <div className="flex flex-wrap gap-2">
              <Input
                className="min-w-0 flex-1"
                value={speakText}
                onChange={(event) => setSpeakText(event.target.value)}
                placeholder="Text for the agent to say"
                aria-label="Text for the agent to say"
                aria-invalid={speakBytes > SPEAK_MAX_BYTES}
              />
              <Button type="submit" size="sm" disabled={!canSpeak}>
                {action === "speak" ? <Loader2 className="animate-spin" /> : <Megaphone />} Speak
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={action !== null}
                onClick={() => void runAction("interrupt")}
              >
                {action === "interrupt" ? <Loader2 className="animate-spin" /> : <Hand />} Interrupt
              </Button>
            </div>
            <p className="text-muted-foreground text-xs">
              {speakBytes}/{SPEAK_MAX_BYTES} bytes. Speak works with cascaded agents only, and
              waits for the agent to finish talking. Interrupt stops the current reply without
              ending the session.
            </p>
          </form>
        )}
        {!detail && !error ? (
          <div className="text-muted-foreground flex items-center gap-2 py-6 text-sm">
            <Loader2 className="size-4 animate-spin" /> Waiting for the session...
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-sm font-medium">Post-call analysis</p>
            <SessionAnalysisView analysis={detail?.analysis} final={final} />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
