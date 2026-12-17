import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import { cn, uid } from "@/lib/utils";
import {
  AlertCircleIcon,
  CheckIcon,
  CloseIcon,
  InfoIcon,
} from "./icons";

type ToastVariant = "default" | "success" | "error" | "info";

export interface ToastInput {
  title: string;
  description?: string;
  variant?: ToastVariant;
}

interface ToastItem extends ToastInput {
  id: string;
}

interface ToastContextValue {
  toast: (input: ToastInput | string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const ICONS: Record<ToastVariant, ReactNode> = {
  default: <InfoIcon size={15} />,
  info: <InfoIcon size={15} />,
  success: <CheckIcon size={15} />,
  error: <AlertCircleIcon size={15} />,
};

const ICON_CLASSES: Record<ToastVariant, string> = {
  default: "text-primary",
  info: "text-primary",
  success: "text-emerald-500",
  error: "text-destructive",
};

const TOAST_DURATION = 5_000;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const timersRef = useRef<Map<string, number>>(new Map());

  const removeToast = useCallback((id: string) => {
    setToasts((items) => items.filter((item) => item.id !== id));
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
  }, []);

  const toast = useCallback(
    (input: ToastInput | string) => {
      const item: ToastItem = {
        ...(typeof input === "string" ? { title: input } : input),
        id: uid("toast"),
      };
      setToasts((items) => [...items.slice(-3), item]);
      const timer = window.setTimeout(() => removeToast(item.id), TOAST_DURATION);
      timersRef.current.set(item.id, timer);
    },
    [removeToast],
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((timer) => window.clearTimeout(timer));
      timers.clear();
    };
  }, []);

  const value = useMemo<ToastContextValue>(() => ({ toast }), [toast]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        role="status"
        className="pointer-events-none fixed left-1/2 top-16 z-[100] flex w-[calc(100vw-2rem)] max-w-sm -translate-x-1/2 flex-col gap-2 sm:top-[4.5rem]"
      >
        {toasts.map((item) => {
          const variant = item.variant ?? "default";
          return (
            <div
              key={item.id}
              className="pointer-events-auto flex items-start gap-2.5 rounded-xl border border-border bg-card/95 px-3.5 py-3 text-foreground shadow-xl backdrop-blur animate-toast-in"
            >
              <span className={cn("mt-0.5 shrink-0", ICON_CLASSES[variant])}>
                {ICONS[variant]}
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold leading-5">{item.title}</p>
                {item.description ? (
                  <p className="mt-0.5 break-words text-[11px] leading-4 text-muted-foreground">
                    {item.description}
                  </p>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => removeToast(item.id)}
                className="mt-0.5 shrink-0 rounded p-0.5 text-muted-foreground transition-colors hover:text-foreground"
                aria-label="关闭提示"
              >
                <CloseIcon size={13} />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error("useToast 必须在 <ToastProvider> 内使用");
  }
  return context;
}
