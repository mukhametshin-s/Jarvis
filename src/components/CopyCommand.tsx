import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { cn } from "@/utils/cn";

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const el = document.createElement("textarea");
    el.value = text;
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.append(el);
    el.select();
    const ok = document.execCommand("copy");
    el.remove();
    return ok;
  }
}

export function CopyCommand({
  text,
  prompt = "PS>",
  className,
}: {
  text: string;
  prompt?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    if (await copyText(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    }
  }

  return (
    <div
      className={cn(
        "group flex items-start gap-3 rounded-xl border border-edge bg-[#090d14] py-3 pr-2 pl-4",
        className,
      )}
    >
      <span className="mt-0.5 select-none font-mono text-xs text-cyan/70">{prompt}</span>
      <code className="min-w-0 flex-1 font-mono text-[13px] leading-relaxed break-words whitespace-pre-wrap text-[#d8e6f6]">
        {text}
      </code>
      <button
        type="button"
        onClick={onCopy}
        aria-label={copied ? "Скопировано" : "Копировать команду"}
        title="Копировать"
        className="grid size-9 shrink-0 cursor-pointer place-items-center rounded-lg text-muted transition hover:bg-white/5 hover:text-cyan"
      >
        {copied ? <Check size={18} className="text-cyan" /> : <Copy size={18} />}
      </button>
    </div>
  );
}
