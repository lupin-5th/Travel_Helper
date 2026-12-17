import { useRef, useState } from "react";
import type { KnowledgeDocKind } from "@/types";

export interface KnowledgeUploadController {
  city: string;
  setCity: (value: string) => void;
  /** 资料类型：guide=攻略，insights=心得；默认 "guide" */
  kind: KnowledgeDocKind;
  setKind: (kind: KnowledgeDocKind) => void;
  file: File | null;
  selectFile: (file: File | null) => void;
  uploading: boolean;
  error: string;
  setError: (message: string) => void;
  inputRef: React.RefObject<HTMLInputElement | null>;
  submit: () => Promise<boolean>;
  reset: () => void;
}

/**
 * 知识库上传表单的共享逻辑（侧边栏面板与知识库页面复用）。
 * 只做本地非空校验；实际上传由 onUpload 回调（后端写入 Qdrant）完成。
 * kind 由两个页面各自的类型选择器控制，缺省为 "guide"（攻略）。
 */
export function useKnowledgeUpload(
  onUpload: (
    file: File,
    cityName: string,
    kind: KnowledgeDocKind,
  ) => Promise<boolean>,
): KnowledgeUploadController {
  const [city, setCity] = useState("");
  const [kind, setKind] = useState<KnowledgeDocKind>("guide");
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selectFile = (next: File | null) => {
    setError("");
    setFile(next);
  };

  const submit = async (): Promise<boolean> => {
    setError("");
    if (!city.trim()) {
      setError("请填写城市名称");
      return false;
    }
    if (!file) {
      setError("请选择要上传的资料文档");
      return false;
    }
    setUploading(true);
    try {
      const success = await onUpload(file, city.trim(), kind);
      if (success) {
        setFile(null);
        if (inputRef.current) inputRef.current.value = "";
      }
      return success;
    } finally {
      setUploading(false);
    }
  };

  const reset = () => {
    setCity("");
    setFile(null);
    setError("");
    if (inputRef.current) inputRef.current.value = "";
  };

  return {
    city,
    setCity,
    kind,
    setKind,
    file,
    selectFile,
    uploading,
    error,
    setError,
    inputRef,
    submit,
    reset,
  };
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}
