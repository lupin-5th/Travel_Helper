import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";
import { ChevronDownIcon } from "./icons";
import { Input } from "./input";

export interface ComboboxProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  options: string[];
  placeholder?: string;
  emptyText?: string;
  disabled?: boolean;
  invalid?: boolean;
  "aria-label"?: string;
  className?: string;
}

interface PopoverRect {
  top: number;
  left: number;
  width: number;
}

/**
 * 可输入的下拉选择框：
 * - options 由后端返回时提供下拉选择；
 * - 同时允许手动输入模型名（后端未接入时不至于卡死表单）；
 * - 弹层通过 portal 渲染，避免被侧边栏滚动容器裁剪。
 */
export function Combobox({
  id,
  value,
  onChange,
  options,
  placeholder,
  emptyText = "暂无可用模型",
  disabled,
  invalid,
  "aria-label": ariaLabel,
  className,
}: ComboboxProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(-1);
  const [editing, setEditing] = useState(false);
  const [rect, setRect] = useState<PopoverRect | null>(null);

  const filtered = useMemo(() => {
    const query = editing ? value.trim().toLowerCase() : "";
    if (!query) return options;
    return options.filter((option) => option.toLowerCase().includes(query));
  }, [editing, options, value]);

  const updateRect = useCallback(() => {
    const element = inputRef.current;
    if (!element) return;
    const box = element.getBoundingClientRect();
    setRect({
      top: box.bottom + 4,
      left: box.left,
      width: box.width,
    });
  }, []);

  const openList = useCallback(() => {
    if (disabled) return;
    updateRect();
    setOpen(true);
  }, [disabled, updateRect]);

  const closeList = useCallback(() => {
    setOpen(false);
    setEditing(false);
    setHighlighted(-1);
  }, []);

  const selectOption = useCallback(
    (option: string) => {
      onChange(option);
      setEditing(false);
      closeList();
      inputRef.current?.focus({ preventScroll: true });
    },
    [closeList, onChange],
  );

  useEffect(() => {
    if (!open) return;
    updateRect();

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (inputRef.current?.contains(target) || listRef.current?.contains(target)) {
        return;
      }
      closeList();
    };
    const handleViewportChange = () => closeList();

    document.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("resize", handleViewportChange);
    window.addEventListener("scroll", handleViewportChange, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("resize", handleViewportChange);
      window.removeEventListener("scroll", handleViewportChange, true);
    };
  }, [closeList, open, updateRect]);

  const height = Math.min(216, Math.max(44, filtered.length * 34 + 8));

  return (
    <div className={cn("relative", className)}>
      <Input
        id={id}
        ref={inputRef}
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={open ? `${id ?? "combobox"}-listbox` : undefined}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        invalid={invalid}
        className="pr-9 font-mono text-[13px]"
        onChange={(event) => {
          onChange(event.target.value);
          setEditing(true);
          openList();
          setHighlighted(-1);
        }}
        onFocus={() => {
          setEditing(false);
          openList();
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            openList();
            setHighlighted((index) =>
              filtered.length === 0 ? -1 : Math.min(index + 1, filtered.length - 1),
            );
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setHighlighted((index) => Math.max(index - 1, 0));
          } else if (event.key === "Enter") {
            if (open && highlighted >= 0 && filtered[highlighted]) {
              event.preventDefault();
              selectOption(filtered[highlighted]);
            }
          } else if (event.key === "Escape") {
            event.preventDefault();
            closeList();
          }
        }}
      />
      <button
        type="button"
        tabIndex={-1}
        disabled={disabled}
        aria-label="展开模型列表"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          if (open) {
            closeList();
          } else {
            openList();
            inputRef.current?.focus({ preventScroll: true });
          }
        }}
        className="absolute right-1 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
      >
        <ChevronDownIcon
          size={14}
          className={cn("transition-transform", open && "rotate-180")}
        />
      </button>

      {open && rect
        ? createPortal(
            <div
              ref={listRef}
              id={`${id ?? "combobox"}-listbox`}
              role="listbox"
              style={{
                position: "fixed",
                top: rect.top,
                left: Math.max(
                  8,
                  Math.min(rect.left, window.innerWidth - rect.width - 8),
                ),
                width: Math.max(rect.width, 160),
                maxHeight: height,
              }}
              className="scrollbar-thin z-[90] overflow-y-auto rounded-lg border border-border bg-card p-1 text-foreground shadow-xl animate-overlay-in"
            >
              {filtered.length === 0 ? (
                <p className="px-2.5 py-2 text-[11px] leading-4 text-muted-foreground">
                  {options.length === 0
                    ? emptyText
                    : "无匹配项，可直接使用输入的模型名"}
                </p>
              ) : (
                filtered.map((option, index) => (
                  <button
                    key={option}
                    type="button"
                    role="option"
                    aria-selected={option === value}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => selectOption(option)}
                    onMouseEnter={() => setHighlighted(index)}
                    className={cn(
                      "flex w-full items-center rounded-md px-2.5 py-1.5 text-left font-mono text-xs transition-colors",
                      index === highlighted || option === value
                        ? "bg-accent text-accent-foreground"
                        : "text-foreground hover:bg-muted",
                    )}
                  >
                    <span className="truncate">{option}</span>
                  </button>
                ))
              )}
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
