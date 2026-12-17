import { useMemo, useState } from "react";
import type { KnowledgeCollection, KnowledgeDocKind, KnowledgeState } from "@/types";
import { cn, formatDateTime } from "@/lib/utils";
import { KNOWLEDGE_KIND_OPTIONS, knowledgeKindMeta } from "@/lib/constants";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { PageBody, PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, NoticeBar, SectionCard } from "@/components/layout/primitives";
import { formatFileSize, useKnowledgeUpload } from "@/hooks/useKnowledgeUpload";
import {
  AlertCircleIcon,
  BookOpenIcon,
  DatabaseIcon,
  FileTextIcon,
  RefreshIcon,
  SearchIcon,
  SpinnerIcon,
  TrashIcon,
  UploadIcon,
} from "@/components/ui/icons";

const ACCEPTED_FILE_TYPES = ".md,.markdown,.txt";

export interface KnowledgeViewProps {
  knowledge: KnowledgeState;
  backendConfigured: boolean;
  onRefresh: () => Promise<void>;
  onUploadDoc: (
    file: File,
    cityName: string,
    kind: KnowledgeDocKind,
  ) => Promise<boolean>;
  onDeleteCollection: (collectionId: string) => Promise<boolean>;
}

/**
 * 知识库页面：上传城市资料 + 管理 Qdrant 集合。
 * 同一城市可能同时存在攻略（guide）与心得（insights）两个集合，列表按后端返回逐行展示。
 * 列表完全来自后端；未接入后端时展示空状态，不内置任何假数据。
 */
export function KnowledgeView({
  knowledge,
  backendConfigured,
  onRefresh,
  onUploadDoc,
  onDeleteCollection,
}: KnowledgeViewProps) {
  const upload = useKnowledgeUpload(onUploadDoc);
  const [query, setQuery] = useState("");
  const [dragging, setDragging] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<KnowledgeCollection | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return knowledge.items;
    return knowledge.items.filter(
      (item) =>
        item.city.toLowerCase().includes(keyword) ||
        item.id.toLowerCase().includes(keyword),
    );
  }, [knowledge.items, query]);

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
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        icon={<DatabaseIcon size={16} />}
        title="知识库"
        description="Qdrant 城市旅游资料知识库 · 供 Agent 检索"
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => void onRefresh()}
            disabled={knowledge.loading || !backendConfigured}
          >
            {knowledge.loading ? <SpinnerIcon size={13} /> : <RefreshIcon size={13} />}
            刷新
          </Button>
        }
      />

      <PageBody>
        <div className="grid gap-4 lg:grid-cols-[360px_minmax(0,1fr)]">
          <div className="space-y-4">
            {!backendConfigured ? (
              <NoticeBar icon={<AlertCircleIcon size={13} />}>
                后端尚未接入（VITE_API_BASE_URL），上传与列表功能需要后端 Qdrant 接口支持。
              </NoticeBar>
            ) : null}

            <SectionCard
              title="上传资料文档"
              description="文件由后端解析并写入 Qdrant 集合"
            >
              <div className="space-y-3">
                <div className="space-y-1.5">
                  <Label htmlFor="knowledge-page-city">城市名称</Label>
                  <Input
                    id="knowledge-page-city"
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
                    className="grid grid-cols-2 gap-2"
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
                            "flex flex-col items-start gap-0.5 rounded-lg border px-3 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60",
                            active
                              ? "border-primary/60 bg-accent/60 text-foreground"
                              : "border-border bg-background text-muted-foreground hover:border-primary/40 hover:text-foreground",
                          )}
                        >
                          <span className="text-xs font-medium">
                            {option.label}
                          </span>
                          <span className="text-[10px] leading-4">
                            {option.description}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="knowledge-page-file">资料文档</Label>
                  <input
                    ref={upload.inputRef}
                    id="knowledge-page-file"
                    type="file"
                    accept={ACCEPTED_FILE_TYPES}
                    className="sr-only"
                    onChange={(event) =>
                      upload.selectFile(event.target.files?.[0] ?? null)
                    }
                    disabled={upload.uploading}
                  />
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => upload.inputRef.current?.click()}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        upload.inputRef.current?.click();
                      }
                    }}
                    onDragOver={(event) => {
                      event.preventDefault();
                      setDragging(true);
                    }}
                    onDragLeave={() => setDragging(false)}
                    onDrop={(event) => {
                      event.preventDefault();
                      setDragging(false);
                      const dropped = event.dataTransfer.files?.[0] ?? null;
                      if (dropped) upload.selectFile(dropped);
                    }}
                    className={cn(
                      "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-8 text-center transition-colors",
                      dragging
                        ? "border-primary bg-accent/60"
                        : "border-border hover:border-primary/40 hover:bg-muted/40",
                    )}
                  >
                    <UploadIcon size={20} className="text-muted-foreground" />
                    <p className="text-xs font-medium text-foreground">
                      点击选择或拖拽文件到此处
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      支持 Markdown（.md / .markdown）与 TXT
                    </p>
                    {upload.file ? (
                      <p className="mt-1 rounded-full bg-muted px-2.5 py-0.5 text-[11px] text-foreground">
                        {upload.file.name} · {formatFileSize(upload.file.size)}
                      </p>
                    ) : null}
                  </div>
                </div>

                {upload.error ? (
                  <p className="text-[11px] leading-4 text-destructive">
                    {upload.error}
                  </p>
                ) : null}

                <div className="flex items-center gap-2">
                  <Button
                    className="flex-1"
                    onClick={() => void upload.submit()}
                    disabled={upload.uploading}
                  >
                    {upload.uploading ? (
                      <SpinnerIcon size={14} />
                    ) : (
                      <UploadIcon size={14} />
                    )}
                    {upload.uploading ? "正在上传…" : "上传资料文档"}
                  </Button>
                  {upload.file || upload.city ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={upload.reset}
                      disabled={upload.uploading}
                    >
                      清空
                    </Button>
                  ) : null}
                </div>
              </div>
            </SectionCard>
          </div>

          <SectionCard
            title="已上传知识库"
            description={`${knowledge.items.length} 个集合`}
            actions={
              knowledge.items.length > 0 ? (
                <div className="relative w-44 sm:w-56">
                  <SearchIcon
                    size={13}
                    className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground"
                  />
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="搜索城市 / 集合"
                    aria-label="搜索知识库"
                    className="h-8 pl-7 text-xs"
                  />
                </div>
              ) : null
            }
          >
            {knowledge.error ? (
              <div className="rounded-xl border border-destructive/25 bg-destructive/5 px-3 py-2.5 text-xs leading-5 text-destructive">
                {knowledge.error}
              </div>
            ) : knowledge.loading && knowledge.items.length === 0 ? (
              <p className="flex items-center justify-center gap-2 py-10 text-xs text-muted-foreground">
                <SpinnerIcon size={14} />
                正在读取知识库…
              </p>
            ) : knowledge.items.length === 0 ? (
              <EmptyState
                icon={<BookOpenIcon size={22} />}
                title="尚未上传知识库资料"
                description="在左侧填写城市并上传资料文档，后端写入 Qdrant 后会展示在这里。"
                className="border-none bg-transparent py-10"
              />
            ) : filtered.length === 0 ? (
              <p className="py-10 text-center text-xs text-muted-foreground">
                没有匹配「{query}」的集合
              </p>
            ) : (
              <ul className="grid gap-3 sm:grid-cols-2">
                {filtered.map((item) => (
                  <li
                    key={item.id}
                    className="group flex items-start gap-3 rounded-xl border border-border bg-background/60 p-3 transition-colors hover:border-primary/30"
                  >
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-muted text-muted-foreground">
                      <FileTextIcon size={15} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <p className="truncate text-xs font-semibold text-foreground">
                          {item.city}
                        </p>
                        <Badge
                          variant={item.kind === "insights" ? "success" : "primary"}
                          className="shrink-0"
                        >
                          {knowledgeKindMeta(item.kind).label}
                        </Badge>
                      </div>
                      <p className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                        {item.id}
                      </p>
                      <p className="mt-1 text-[11px] text-muted-foreground">
                        {item.documentCount} 篇文档 · {formatDateTime(item.updatedAt)}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setPendingDelete(item)}
                      disabled={deletingId === item.id}
                      aria-label={`删除知识库：${item.city} · ${knowledgeKindMeta(item.kind).label}`}
                      title="删除知识库条目"
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-100 transition-all hover:bg-destructive/10 hover:text-destructive sm:opacity-0 sm:group-hover:opacity-100 disabled:opacity-50"
                    >
                      {deletingId === item.id ? (
                        <SpinnerIcon size={13} />
                      ) : (
                        <TrashIcon size={13} />
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>
        </div>
      </PageBody>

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
            <Button variant="destructive" size="sm" onClick={() => void handleDelete()}>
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
