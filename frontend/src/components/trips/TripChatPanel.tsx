import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  AlertCircle,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  Send,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  TRIP_CHAT_MAX_LENGTH,
  useTripChat,
  type ChatMessageItem,
} from "@/hooks/useTripChat";
import { cn } from "@/lib/utils";
import type { ChatParticipantRole, TripStatus } from "@/types/passenger";

export interface TripChatPanelProps {
  tripId: string | undefined;
  tripStatus?: TripStatus;
  currentRole: ChatParticipantRole;
  counterpartName?: string | null;
  enabled?: boolean;
  createWebSocket?: (url: string) => WebSocket;
}

function formatMessageTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return "";
  }
  return d.toLocaleTimeString("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function connectionBadge(
  status: string,
  isTerminal: boolean
): { label: string; variant: "success" | "warning" | "danger" | "neutral" } {
  if (isTerminal || status === "terminal") {
    return { label: "Read-only", variant: "neutral" };
  }
  switch (status) {
    case "connected":
      return { label: "Live", variant: "success" };
    case "reconnecting":
    case "connecting":
      return { label: "Reconnecting", variant: "warning" };
    case "disconnected":
      return { label: "Disconnected", variant: "danger" };
    default:
      return { label: "Idle", variant: "neutral" };
  }
}

export function TripChatPanel({
  tripId,
  tripStatus,
  currentRole,
  counterpartName,
  enabled = true,
  createWebSocket,
}: TripChatPanelProps) {
  const [draft, setDraft] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const chat = useTripChat({
    tripId,
    tripStatus,
    currentRole,
    enabled,
    createWebSocket,
  });

  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [chat.messages.length]);

  const badge = connectionBadge(chat.connectionStatus, chat.isTerminal);
  const charCount = draft.length;
  const isOverLimit = charCount > TRIP_CHAT_MAX_LENGTH;
  const counterpartLabel =
    counterpartName?.trim() ||
    (currentRole === "passenger" ? "Driver" : "Passenger");

  const submitDraft = async () => {
    if (!chat.canSend) {
      return;
    }
    if (!draft.trim()) {
      setValidationError("Enter a message before sending.");
      return;
    }
    if (draft.length > TRIP_CHAT_MAX_LENGTH) {
      setValidationError(
        `Message cannot exceed ${TRIP_CHAT_MAX_LENGTH} characters.`
      );
      return;
    }
    setValidationError(null);
    const bodyToSend = draft;
    setDraft("");
    await chat.sendMessage(bodyToSend);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    void submitDraft();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitDraft();
    }
  };

  return (
    <Card aria-label="In-Trip Chat">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
        <div className="flex items-center gap-2">
          <MessageSquare className="h-4 w-4 text-primary" aria-hidden="true" />
          <CardTitle>Trip Chat</CardTitle>
          <span className="text-body-sm text-secondary-text">
            with {counterpartLabel}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <Badge variant={badge.variant}>{badge.label}</Badge>
          {chat.canSend &&
          chat.connectionStatus !== "connected" &&
          chat.connectionStatus !== "connecting" ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={chat.reconnectNow}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Reconnect</span>
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-3 pt-gutter-md">
        {chat.lastWsError && !chat.isTerminal ? (
          <div
            role="status"
            className="rounded border border-warning/30 bg-warning-container px-3 py-2 text-body-sm text-warning-on-container"
          >
            {chat.lastWsError}
          </div>
        ) : null}

        {chat.historyError ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center justify-between gap-2 rounded bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{chat.historyError}</span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => {
                void chat.refreshHistory();
              }}
            >
              Retry
            </Button>
          </div>
        ) : null}

        {/* Scrollable message list */}
        <div
          role="log"
          aria-live="polite"
          aria-label="Trip chat messages"
          className="flex max-h-72 min-h-[160px] flex-col gap-2.5 overflow-y-auto rounded-md border border-border bg-surface-subtle/40 p-3"
        >
          {chat.isLoadingHistory ? (
            <div className="space-y-2" aria-label="Loading chat messages">
              <div className="h-10 w-2/3 animate-pulse rounded bg-surface-subtle" />
              <div className="ml-auto h-10 w-1/2 animate-pulse rounded bg-surface-subtle" />
            </div>
          ) : chat.messages.length === 0 ? (
            <p className="my-auto text-center text-body-sm text-secondary-text">
              No messages yet. Coordinate pickup or drop-off details here.
            </p>
          ) : (
            chat.messages.map((msg: ChatMessageItem) => {
              const isOwn = msg.sender_role === currentRole;
              const senderLabel = isOwn
                ? "You"
                : msg.sender_display_name?.trim() ||
                  (msg.sender_role === "driver" ? "Driver" : "Passenger");
              return (
                <div
                  key={msg.localId}
                  className={cn(
                    "flex max-w-[85%] flex-col gap-1",
                    isOwn ? "ml-auto items-end" : "mr-auto items-start"
                  )}
                >
                  <div className="flex items-center gap-2 text-[11px] text-secondary-text">
                    <span className="font-medium text-foreground">
                      {senderLabel}
                    </span>
                    <span className="tabular-nums">
                      {formatMessageTime(msg.created_at)}
                    </span>
                  </div>
                  <div
                    className={cn(
                      "whitespace-pre-wrap break-words rounded-lg px-3 py-2 text-body-sm",
                      isOwn
                        ? "bg-primary text-primary-foreground"
                        : "border border-border bg-surface text-foreground"
                    )}
                  >
                    {msg.body}
                  </div>
                  {isOwn ? (
                    <div className="flex items-center gap-2 text-[11px] text-secondary-text">
                      {msg.deliveryState === "sending" ? (
                        <span>Sending...</span>
                      ) : msg.deliveryState === "failed" ? (
                        <>
                          <span className="text-danger">
                            {msg.errorMessage ?? "Failed to send"}
                          </span>
                          {msg.client_message_id ? (
                            <button
                              type="button"
                              onClick={() => {
                                if (msg.client_message_id) {
                                  void chat.retryMessage(msg.client_message_id);
                                }
                              }}
                              className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
                            >
                              <RotateCcw
                                className="h-3 w-3"
                                aria-hidden="true"
                              />
                              <span>Retry</span>
                            </button>
                          ) : null}
                        </>
                      ) : (
                        <span>Sent</span>
                      )}
                    </div>
                  ) : null}
                </div>
              );
            })
          )}
          <div ref={bottomRef} />
        </div>

        {/* Composer or Read-Only Notice */}
        {chat.isTerminal ? (
          <p
            role="status"
            className="rounded border border-border bg-surface-subtle/60 px-3 py-2 text-body-sm text-secondary-text"
          >
            Chat is read-only because this trip has ended.
          </p>
        ) : !chat.canSend ? (
          <p
            role="status"
            className="rounded border border-border bg-surface-subtle/60 px-3 py-2 text-body-sm text-secondary-text"
          >
            Chat becomes available once the trip is accepted.
          </p>
        ) : (
          <form onSubmit={handleSubmit} className="flex flex-col gap-2">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
              <div className="flex-1">
                <label htmlFor={`trip-chat-input-${tripId}`} className="sr-only">
                  Message
                </label>
                <textarea
                  id={`trip-chat-input-${tripId}`}
                  rows={2}
                  value={draft}
                  onChange={(e) => {
                    setDraft(e.target.value);
                    if (validationError) {
                      setValidationError(null);
                    }
                  }}
                  onKeyDown={handleKeyDown}
                  placeholder={`Message ${counterpartLabel}...`}
                  aria-invalid={isOverLimit || Boolean(validationError)}
                  className={cn(
                    "w-full resize-none rounded-md border bg-surface px-3 py-2 text-body-sm text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2 focus:ring-primary/30",
                    isOverLimit || validationError
                      ? "border-danger"
                      : "border-border"
                  )}
                />
              </div>
              <Button
                type="submit"
                size="sm"
                disabled={isOverLimit}
                className="sm:h-10"
              >
                <Send className="h-4 w-4" aria-hidden="true" />
                <span>Send</span>
              </Button>
            </div>

            <div className="flex items-center justify-between gap-2 text-[11px]">
              <span
                role={validationError || isOverLimit ? "alert" : undefined}
                className={cn(
                  validationError || isOverLimit
                    ? "text-danger"
                    : "text-secondary-text"
                )}
              >
                {validationError
                  ? validationError
                  : isOverLimit
                    ? `Message cannot exceed ${TRIP_CHAT_MAX_LENGTH} characters.`
                    : "Plain text only • Enter to send"}
              </span>
              <span
                className={cn(
                  "tabular-nums",
                  isOverLimit ? "font-medium text-danger" : "text-secondary-text"
                )}
              >
                {charCount} / {TRIP_CHAT_MAX_LENGTH}
              </span>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
