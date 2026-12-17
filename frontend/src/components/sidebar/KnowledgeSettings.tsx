import { useState } from "react";
import type { KnowledgeCollection, KnowledgeDocKind, KnowledgeState } from "@/types";
import { cn, formatDateTime } from "@/lib/utils";
import { KNOWLEDGE_KIND_OPTIONS, knowledgeKindMeta } from "@/lib/constants";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { useKnowledgeUpload } from "@/hooks/useKnowledgeUpload";
import {
  AlertCircleIcon,
  BookOpenIcon,
  DatabaseIcon,
  FileTextIcon,
  RefreshIcon,
  SpinnerIcon,
  TrashIcon,
  UploadIcon,
} from "@/components/ui/icons";

export interface KnowledgeSettingsProps {
  knowledge: KnowledgeState;
  backendConfigured: boolean;
  onRefresh: () => Promise<void>;
  /** 触发 onKnowledgeUpload(file, cityName, kind)（需求中也称 onUploadDoc） */
  onUploadDoc: (
    file: File,
    cityName: string,
    kind: KnowledgeDocKind,
  ) => Promise<boolean>;
  /** 触发 onDeleteCollection(collectionId) */
  onDeleteCollection: (collectionId: string) => Promise<boolean>;
}

const ACCEPTED_FILE_TYPES = ".md,.markdown,.txt";

/**
 * 知识库管理（侧边栏面板版）。
 * 支持攻略（guide）/ 心得（insights）两类资料；同一城市可各有一个集合。
 * 列表与上传结果全部依赖后端；未接入时只展示空状态，不伪造知识库条目。
 */
export function KnowledgeSettingsSection({
  knowledge,
  backendConfigured,
  onRefresh,
  onUploadDoc,
  onDeleteCollection,
}: KnowledgeSettingsProps) {
  const upload = useKnowledgeUpload(onUploadDoc);
  const [pendingDelete, setPendingDelete] = useState<KnowledgeCollection | null>(
    null,
  );
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const handleDelete = async () => {
    if (!pendingDelete) return;
    const target = pendingDelete;
    setPendingDelete(null);
    setDeletingId(target.id);
    try {
      await onDeleteCollection(target.id);
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div className="space-y-4">
      <section className="space-y-2 rounded-xl border border-border bg-card p-3">
        <div className="flex items-start gap-2">
          <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
            <DatabaseIcon size={14} />
          </span>
          <div className="min-w-0">
            <h3 className="text-xs font-semibold text-foreground">
              Qdrant 旅游资料知识库
            </h3>
            <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
              上传城市旅游资料（攻略 / 心得），供 Agent 在规划行程时检索。文件由后端写入 Qdrant。
            </p>
          </div>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="knowledge-city">城市名称</Label>
          <Input
            id="knowledge-city"
            value={upload.city}
            placeholder="例如：杭州"
            onChange={(event) => upload.setCity(event.target.value)}
            disabled={upload.uploading}
          />
        </div>

        <div className="space-y-1.5">
          <Label>资料类型</Label>
          <div
            role="radiogroup"
            aria-label="资料类型"
            className="grid grid-cols-2 gap-1.5"
          >
            {KNOWLEDGE_KIND_OPTIONS.map((option) => {
              const active = upload.kind === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => upload.setKind(option.id)}
                  disabled={upload.uploading}
                  className={cn(
                    "rounded-lg border px-2 py-1.5 text-[11px] transition-colors disabled:cursor-not-allowed disabled:opacity-60",
                    active
                      ? "border-primary/60 bg-accent/60 font-medium text-foreground"
                      : "border-border bg-background text-muted-foreground hover:border-primary/40 hover:text-foreground",
                  )}
                >
                  {option.label}
                </button>
              );
            })}
          </div>
          <p className="text-[10px] leading-4 text-muted-foreground">
            {knowledgeKindMeta(upload.kind).description}
          </p>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="knowledge-file">资料文档</Label>
          <input
            ref={upload.inputRef}
            id="knowledge-file"
            type="file"
            accept={ACCEPTED_FILE_TYPES}
            className="sr-only"
            onChange={(event) => upload.selectFile(event.target.files?.[0] ?? null)}
            disabled={upload.uploading}
          />
          <button
            type="button"
            onClick={() => upload.inputRef.current?.click()}
            disabled={upload.uploading}
            className="flex w-full items-center gap-2 rounded-lg border border-dashed border-border bg-background px-3 py-2 text-left text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground disabled:opacity-60"
          >
            <UploadIcon size={13} className="shrink-0" />
            <span className="truncate">
              {upload.file ? upload.file.name : "选择 Markdown / TXT 文件"}
            </span>
          </button>
        </div>

        {upload.error ? (
          <p className="text-[11px] leading-4 text-destructive">{upload.error}</p>
        ) : null}

        <Button
          size="sm"
          className="w-full"
          onClick={() => void upload.submit()}
          disabled={upload.uploading}
        >
          {upload.uploading ? <SpinnerIcon size={13} /> : <UploadIcon size={13} />}
          {upload.uploading ? "正在上传…" : "上传资料文档"}
        </Button>
        <p className="text-[10px] leading-4 text-muted-foreground">
          文件上传后将写入 Qdrant 知识库，并在下方列表中展示。
        </p>
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-foreground">
            已上传知识库
            {knowledge.items.length > 0 ? (
              <span className="ml-1.5 text-[10px] font-normal text-muted-foreground">
                {knowledge.items.length}
              </span>
            ) : null}
          </h3>
          <button
            type="button"
            onClick={() => void onRefresh()}
            disabled={knowledge.loading || !backendConfigured}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
          >
            <RefreshIcon
              size={11}
              className={knowledge.loading ? "animate-spin" : undefined}
            />
            刷新
          </button>
        </div>

        {!backendConfigured ? (
          <p className="flex items-start gap-1.5 rounded-lg border border-border bg-muted/40 px-2.5 py-2 text-[10px] leading-4 text-muted-foreground">
            <AlertCircleIcon size={11} className="mt-0.5 shrink-0" />
            后端尚未接入，暂无知识库数据。接入后这里会展示 Qdrant 中真实存在的城市资料集合。
          </p>
        ) : knowledge.error ? (
          <div className="rounded-lg border border-destructive/25 bg-destructive/5 px-2.5 py-2 text-[10px] leading-4 text-destructive">
            {knowledge.error}
          </div>
        ) : knowledge.loading ? (
          <p className="flex items-center gap-2 px-1 py-3 text-[11px] text-muted-foreground">
            <SpinnerIcon size={12} />
            正在读取知识库…
          </p>
        ) : knowledge.items.length === 0 ? (
          <div className="flex flex-col items-center gap-1.5 rounded-xl border border-dashed border-border px-3 py-6 text-center">
            <BookOpenIcon size={18} className="text-muted-foreground/70" />
            <p className="text-[11px] font-medium text-foreground/80">
              尚未上传知识库资料
            </p>
            <p className="text-[10px] leading-4 text-muted-foreground">
              上传后由后端写入 Qdrant，并在列表中展示。
            </p>
          </div>
        ) : (
          <ul className="space-y-1.5">
            {knowledge.items.map((item) => (
              <li
                key={item.id}
                className="group flex items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-2"
              >
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
                  <FileTextIcon size={13} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-[11px] font-medium text-foreground">
                      {item.city}
                    </span>
                    <Badge
                      variant={item.kind === "insights" ? "success" : "primary"}
                      className="shrink-0 px-1.5 py-0 text-[10px]"
                    >
                      {knowledgeKindMeta(item.kind).label}
                    </Badge>
                  </span>
                  <span className="mt-0.5 block text-[10px] text-muted-foreground">
                    {item.documentCount} 篇文档 · {formatDateTime(item.updatedAt)}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => setPendingDelete(item)}
                  disabled={deletingId === item.id}
                  aria-label={`删除知识库：${item.city} · ${knowledgeKindMeta(item.kind).label}`}
                  title="删除知识库条目"
                  className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-100 transition-all hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100 disabled:opacity-50"
                >
                  {deletingId === item.id ? (
                    <SpinnerIcon size={12} />
                  ) : (
                    <TrashIcon size={12} />
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除知识库条目？"
        description={
          pendingDelete
            ? `将从 Qdrant 中删除「${pendingDelete.city} · ${knowledgeKindMeta(pendingDelete.kind).label}」对应的知识库数据。`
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
              onClick={() => void handleDelete()}
            >
              <TrashIcon size={13} />
              删除
            </Button>
          </>
        }
      >
        <p className="text-xs leading-5 text-muted-foreground">
          该操作会从 Qdrant 删除对应集合，删除后不可恢复。前端不会伪造删除结果。
        </p>
      </Dialog>
    </div>
  );
}
