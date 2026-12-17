import { useState } from "react";
import type { ExportType } from "@/types";
import { Button } from "@/components/ui/button";
import {
  DownloadIcon,
  FileTextIcon,
  ImageIcon,
  SpinnerIcon,
} from "@/components/ui/icons";

export interface ExportBarProps {
  onExport: (type: ExportType) => Promise<void> | void;
  disabled?: boolean;
}

/**
 * 导出按钮组：仅绑定 onExport(type) 回调，文件由后端生成。
 * 前端不会凭空生成 PDF / 图片，也不会展示“导出成功”的假提示。
 */
export function ExportBar({ onExport, disabled }: ExportBarProps) {
  const [pending, setPending] = useState<ExportType | null>(null);

  const handleExport = async (type: ExportType) => {
    if (pending) return;
    setPending(type);
    try {
      await onExport(type);
    } finally {
      setPending(null);
    }
  };

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={disabled || Boolean(pending)}
          onClick={() => void handleExport("pdf")}
          className="justify-center"
        >
          {pending === "pdf" ? (
            <SpinnerIcon size={13} />
          ) : (
            <FileTextIcon size={13} />
          )}
          导出 PDF
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={disabled || Boolean(pending)}
          onClick={() => void handleExport("image")}
          className="justify-center"
        >
          {pending === "image" ? (
            <SpinnerIcon size={13} />
          ) : (
            <ImageIcon size={13} />
          )}
          导出图片
        </Button>
      </div>
      <p className="flex items-center gap-1 text-[10px] leading-4 text-muted-foreground">
        <DownloadIcon size={10} />
        导出文件由后端生成后下载
      </p>
    </div>
  );
}
