import { memo, useState } from "react";
import type { ReactNode } from "react";
import { Children, isValidElement } from "react";
import ReactMarkdown from "react-markdown";
import type { Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { CheckIcon, CopyIcon } from "@/components/ui/icons";

function extractText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

function extractLanguage(children: ReactNode): string | null {
  const first = Children.toArray(children)[0];
  if (isValidElement<{ className?: string }>(first)) {
    const match = /language-([\w-]+)/.exec(first.props.className ?? "");
    return match?.[1] ?? null;
  }
  return null;
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // 浏览器未授权剪贴板时不做假成功提示
    }
  };

  return (
    <button type="button" className="markdown-code__copy" onClick={handleCopy}>
      {copied ? <CheckIcon size={12} /> : <CopyIcon size={12} />}
      {copied ? "已复制" : "复制"}
    </button>
  );
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const language = extractLanguage(children);
  const code = extractText(children).replace(/\n$/, "");
  return (
    <div className="markdown-code">
      <div className="markdown-code__bar">
        <span>{language ?? "code"}</span>
        <CopyButton text={code} />
      </div>
      <pre>
        <code>{children}</code>
      </pre>
    </div>
  );
}

const markdownComponents: Components = {
  a: ({ node: _node, ...props }) => (
    <a {...props} target="_blank" rel="noopener noreferrer" />
  ),
  table: ({ node: _node, ...props }) => (
    <div className="table-scroll">
      <table {...props} />
    </div>
  ),
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  input: ({ node: _node, ...props }) => (
    <input {...props} className="mr-1.5 align-middle accent-blue-600" />
  ),
};

export interface MarkdownProps {
  content: string;
}

/**
 * LLM Markdown 渲染：react-markdown + remark-gfm。
 * 支持表格（行程表 / 预算明细）、列表、代码块、链接等 GFM 语法。
 */
export const Markdown = memo(function Markdown({ content }: MarkdownProps) {
  return (
    <div className="prose-chat">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {content}
      </ReactMarkdown>
    </div>
  );
});
