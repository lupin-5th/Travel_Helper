import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog } from "@/components/ui/dialog";

/** “新增供应商”弹窗：按需求只做骨架，不实现其他供应商的保存逻辑。 */
export function AddProviderDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="新增模型供应商"
      description="预留扩展入口。当前版本仅支持 Ollama 与硅基流动 SiliconFlow。"
      size="sm"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button size="sm" disabled title="新增供应商能力尚未开放">
            保存
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <label className="block space-y-1.5">
          <span className="text-xs font-medium text-foreground/85">供应商名称</span>
          <Input placeholder="例如：OpenAI 兼容服务" disabled />
        </label>
        <label className="block space-y-1.5">
          <span className="text-xs font-medium text-foreground/85">接入方式</span>
          <select
            disabled
            className="h-9 w-full rounded-lg border border-border bg-background px-2 text-sm text-muted-foreground"
            defaultValue="openai-compatible"
          >
            <option value="openai-compatible">OpenAI 兼容（预留）</option>
          </select>
        </label>
        <p className="rounded-lg border border-dashed border-border bg-muted/40 px-3 py-2 text-[11px] leading-5 text-muted-foreground">
          该功能将在后端支持多 provider 动态配置后开放。当前请使用 Ollama 或硅基流动。
        </p>
      </div>
    </Dialog>
  );
}
