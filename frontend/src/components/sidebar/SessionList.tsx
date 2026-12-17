import { useState } from "react";
import type { TripSession } from "@/types";
import { cn, formatRelativeTime } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import {
  MessageSquareIcon,
  TrashIcon,
} from "@/components/ui/icons";

export interface SessionListProps {
  sessions: TripSession[];
  activeSessionId: string | null;
  streamingSessionId: string | null;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}

/** 历史行程列表：数据来自本地会话仓储（后续可替换为后端会话 API）。 */
export function SessionList({
  sessions,
  activeSessionId,
  streamingSessionId,
  onSelect,
  onDelete,
}: SessionListProps) {
  const [pendingDelete, setPendingDelete] = useState<TripSession | null>(null);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center justify-between px-3 pb-1.5 pt-2">
        <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/70">
          历史行程
        </span>
        <span className="text-[10px] tabular-nums text-muted-foreground/60">
          {sessions.length}
        </span>
      </div>

      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {sessions.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-muted text-muted-foreground">
              <MessageSquareIcon size={16} />
            </div>
            <p className="text-xs font-medium text-foreground/80">还没有历史行程</p>
            <p className="text-[11px] leading-5 text-muted-foreground">
              新建一个行程，开始规划你的下一段旅程。
            </p>
          </div>
        ) : (
          <ul className="space-y-0.5">
            {sessions.map((session) => {
              const active = session.id === activeSessionId;
              const isStreaming = session.id === streamingSessionId;
              const turnCount = session.messages.filter(
                (message) => message.role === "user",
              ).length;

              return (
                <li key={session.id} className="group relative">
                  <button
                    type="button"
                    onClick={() => onSelect(session.id)}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex w-full flex-col items-start gap-0.5 rounded-lg px-2.5 py-2 text-left transition-colors",
                      active
                        ? "border border-border bg-card shadow-sm"
                        : "border border-transparent hover:bg-muted/70",
                    )}
                  >
                    <span className="flex w-full items-center gap-1.5 pr-5">
                      {isStreaming ? (
                        <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-primary" />
                      ) : (
                        <MessageSquareIcon
                          size={12}
                          className={cn(
                            "shrink-0",
                            active ? "text-primary" : "text-muted-foreground/70",
                          )}
                        />
                      )}
                      <span
                        className={cn(
                          "truncate text-xs",
                          active
                            ? "font-medium text-foreground"
                            : "text-foreground/80",
                        )}
                      >
                        {session.title}
                      </span>
                    </span>
                    <span className="pl-[18px] text-[10px] text-muted-foreground/70">
                      {formatRelativeTime(session.updatedAt)}
                      {turnCount > 0 ? ` · ${turnCount} 轮` : ""}
                      {isStreaming ? " · 生成中" : ""}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setPendingDelete(session)}
                    aria-label={`删除会话：${session.title}`}
                    title="删除会话"
                    className="absolute right-1.5 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground opacity-100 transition-all hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
                  >
                    <TrashIcon size={12} />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除这条行程？"
        description={
          pendingDelete
            ? `「${pendingDelete.title}」的全部对话记录将从本地移除，该操作不可撤销。`
            : undefined
        }
        size="sm"
        footer={
          <>
            <Button variant="ghost" size="sm" onClick={() => setPendingDelete(null)}>
              取消
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => {
                if (pendingDelete) onDelete(pendingDelete.id);
                setPendingDelete(null);
              }}
            >
              <TrashIcon size={13} />
              删除
            </Button>
          </>
        }
      >
        <p className="text-xs leading-5 text-muted-foreground">
          提示：删除仅影响当前浏览器中的会话缓存；接入后端会话 API 后，将由后端同步删除。
        </p>
      </Dialog>
    </div>
  );
}
