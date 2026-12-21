import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  Cpu,
  Download,
  FileDown,
  FolderLock,
  Menu,
  Mic,
  Monitor,
  Package,
  RefreshCw,
  ShieldCheck,
  Terminal,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import "@fontsource-variable/inter";
import "@fontsource-variable/manrope";
import voice from "@/assets/voice.jpg";
import installScript from "@/assets/Install-Jarvis.ps1?raw";
import { cn } from "@/utils/cn";
import { CopyCommand } from "@/components/CopyCommand";
import {
  CHECKSUM_URL,
  INSTALLER_URL,
  REPO_URL,
  SCRIPT_URL,
  SOURCE_ZIP,
  formatDate,
  formatSize,
  useRelease,
} from "@/lib/release";

const NAV = [
  ["install", "Установка"],
  ["verify", "Проверка"],
  ["after", "После установки"],
  ["faq", "Вопросы"],
] as const;

function GithubMark({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="currentColor" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.65 7.65 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48l-.01 2.2c0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

function Brand() {
  return (
    <a href="#top" className="flex items-center gap-2.5 font-display text-2xl font-extrabold tracking-tight">
      <svg width="32" height="32" viewBox="0 0 36 36" fill="none" stroke="#45e5fc" strokeWidth="4" strokeLinecap="round" aria-hidden>
        <path d="M3 15v6m7-12v18M17 3v30m7-22v14m7-10v6" />
      </svg>
      Jarvis
    </a>
  );
}

function Header() {
  const [open, setOpen] = useState(false);
  return (
    <header className="sticky top-0 z-20 border-b border-[#1a212c] bg-ink/90 backdrop-blur">
      <div className="mx-auto flex h-16 w-[min(1140px,90%)] items-center justify-between gap-6 md:h-[72px]">
        <Brand />
        <nav
          className={cn(
            "items-center gap-9 text-sm font-medium text-[#a7b1c2] md:flex",
            open
              ? "absolute inset-x-0 top-16 flex flex-col gap-0 border-b border-edge bg-[#0d141f] py-2"
              : "hidden",
          )}
        >
          {NAV.map(([id, label]) => (
            <a
              key={id}
              href={`#${id}`}
              onClick={() => setOpen(false)}
              className="py-3 transition hover:text-cyan md:py-0"
            >
              {label}
            </a>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <a
            href={REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="flex h-9 items-center gap-2 rounded-[10px] border border-[#333b49] bg-[#0e131c] px-3.5 text-sm font-medium transition hover:border-[#53657c] hover:bg-[#182331]"
          >
            <GithubMark size={17} />
            GitHub
            <ArrowUpRight size={15} className="hidden text-[#9eabbc] sm:block" />
          </a>
          <button
            type="button"
            className="grid size-9 cursor-pointer place-items-center rounded-lg md:hidden"
            aria-label="Меню"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? <X size={22} /> : <Menu size={22} />}
          </button>
        </div>
      </div>
    </header>
  );
}

function Hero() {
  const rel = useRelease();
  return (
    <section
      id="top"
      className="relative overflow-hidden border-b border-edge"
      style={{ background: "radial-gradient(ellipse at 72% 47%, #061825, transparent 57%), #070b12" }}
    >
      <img
        src={voice}
        alt=""
        className="pointer-events-none absolute top-1/2 left-[38%] hidden w-[82%] max-w-none -translate-y-1/2 mix-blend-screen md:block lg:left-[34%] lg:w-[84%]"
        style={{
          maskImage: "linear-gradient(to right, transparent, #000 23%, #000 94%, transparent)",
          WebkitMaskImage: "linear-gradient(to right, transparent, #000 23%, #000 94%, transparent)",
        }}
      />
      <div className="relative mx-auto w-[min(1140px,90%)] py-16 md:py-24">
        <span className="inline-flex items-center gap-2.5 rounded-full border border-[#184051] bg-[#08202b99] px-3.5 py-1.5 text-[13px] font-medium text-[#64eaff]">
          <i className="live-dot size-[7px] rounded-full bg-[#42e8ff]" />
          Установщик для Windows 10/11
        </span>
        <h1 className="mt-4 mb-5 font-display text-[clamp(64px,9vw,112px)] leading-none font-bold tracking-[-0.06em]">
          Jarvis<span className="text-cyan">.</span>
        </h1>
        <p className="max-w-[520px] text-lg leading-relaxed text-[#bac5d6] md:text-xl">
          Голосовой ассистент F.R.I.D.A.Y. с HUD-интерфейсом. Работает с Gemini, OpenRouter и локальной Ollama.
        </p>

        <div className="mt-8 flex flex-wrap gap-3">
          <a
            href={INSTALLER_URL}
            className="glow-btn inline-flex h-[52px] items-center gap-2.5 rounded-[10px] px-6 text-base font-semibold transition"
          >
            <Download size={20} />
            Скачать для Windows
          </a>
          <a
            href="#install"
            className="inline-flex h-[52px] items-center gap-2.5 rounded-[10px] border border-[#333b49] bg-[#0e131c] px-6 text-base font-semibold transition hover:border-[#53657c] hover:bg-[#182331]"
          >
            <Terminal size={20} />
            Установить командой
          </a>
        </div>

        <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-[#8e9bae]">
          <span className="flex items-center gap-1.5">
            <Monitor size={15} /> Windows 10/11 x64
          </span>
          <span className="hidden h-3.5 w-px bg-[#334050] sm:block" />
          <span>Права администратора не нужны</span>
          <span className="hidden h-3.5 w-px bg-[#334050] sm:block" />
          <span>Python не нужен</span>
        </div>

        <div className="card mt-10 inline-grid max-w-full grid-cols-2 gap-x-8 gap-y-3 bg-[#0c111acc] px-6 py-4 text-sm backdrop-blur sm:grid-cols-4">
          <Stat label="Версия" value={rel.tag} accent />
          <Stat label="Размер" value={formatSize(rel.size)} />
          <Stat label="Выпущена" value={formatDate(rel.date) || "—"} />
          <Stat
            label="Источник"
            value={rel.loading ? "Проверяем…" : rel.live ? "GitHub, актуально" : "Сохранённые данные"}
          />
        </div>
      </div>
    </section>
  );
}

function Stat({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div>
      <div className="text-xs text-muted">{label}</div>
      <div className={cn("mt-0.5 font-semibold", accent && "text-cyan")}>{value}</div>
    </div>
  );
}

type Method = "exe" | "ps" | "src";

function Methods() {
  const [method, setMethod] = useState<Method>("exe");
  const tabs: [Method, string, ReactNode][] = [
    ["exe", "Установщик .exe", <Package key="i" size={18} />],
    ["ps", "PowerShell", <Terminal key="i" size={18} />],
    ["src", "Из исходников", <FileDown key="i" size={18} />],
  ];

  return (
    <section id="install" className="mx-auto w-[min(1140px,90%)] py-16">
      <div className="mb-8 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="font-display text-3xl font-bold tracking-tight md:text-4xl">Выберите способ установки</h2>
          <p className="mt-2 text-muted">Все способы ставят одну и ту же программу и сохраняют ваши настройки при обновлении.</p>
        </div>
      </div>

      <div role="tablist" className="mb-6 inline-flex max-w-full flex-wrap gap-1 rounded-xl border border-edge bg-panel p-1">
        {tabs.map(([id, label, icon]) => (
          <button
            key={id}
            role="tab"
            aria-selected={method === id}
            onClick={() => setMethod(id)}
            className={cn(
              "flex h-10 cursor-pointer items-center gap-2 rounded-lg px-4 text-sm font-semibold transition",
              method === id ? "bg-[#14303d] text-cyan" : "text-[#a7b1c2] hover:text-white",
            )}
          >
            {icon}
            {label}
          </button>
        ))}
      </div>

      {method === "exe" && <ExeMethod />}
      {method === "ps" && <PowerShellMethod />}
      {method === "src" && <SourceMethod />}
    </section>
  );
}

function StepList({ steps }: { steps: [string, string][] }) {
  return (
    <ol className="grid gap-4 md:grid-cols-2">
      {steps.map(([title, text], i) => (
        <li key={title} className="card flex gap-4 p-5">
          <b className="grid size-9 shrink-0 place-items-center rounded-full border border-[#184051] bg-[#0b2733] font-display text-base text-cyan">
            {i + 1}
          </b>
          <div>
            <h3 className="font-display text-lg font-bold tracking-tight">{title}</h3>
            <p className="mt-1 text-[15px] leading-relaxed text-muted">{text}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

function ExeMethod() {
  return (
    <div className="space-y-6">
      <StepList
        steps={[
          ["Скачайте Jarvis-Setup-x64.exe", "Файл из последнего релиза на GitHub. Рядом лежит контрольная сумма SHA-256."],
          ["Запустите файл", "SmartScreen может предупредить о неизвестном издателе: подписи пока нет. Нажмите «Подробнее» → «Выполнить в любом случае»."],
          ["Выберите параметры", "Ярлык на рабочем столе и автозапуск с Windows — по желанию. Нет WebView2 — установщик скачает его сам."],
          ["Откройте Jarvis", "Скажите «Пятница, который час?» или введите «время». В настройках HUD выберите Gemini, OpenRouter или Ollama."],
        ]}
      />
      <div className="flex flex-wrap gap-3">
        <a href={INSTALLER_URL} className="glow-btn inline-flex h-12 items-center gap-2.5 rounded-[10px] px-6 font-semibold transition">
          <Download size={19} /> Скачать установщик
        </a>
        <a
          href={CHECKSUM_URL}
          className="inline-flex h-12 items-center gap-2.5 rounded-[10px] border border-[#333b49] bg-[#0e131c] px-6 font-semibold transition hover:border-[#53657c] hover:bg-[#182331]"
        >
          <ShieldCheck size={19} /> SHA-256
        </a>
      </div>
    </div>
  );
}

interface Opts {
  desktop: boolean;
  autostart: boolean;
  ollama: boolean;
  silent: boolean;
  uninstall: boolean;
  model: string;
}

function buildCommand(o: Opts) {
  const flags: string[] = [];
  if (o.uninstall) {
    flags.push("-Uninstall");
    if (o.silent) flags.push("-Silent");
  } else {
    if (o.desktop) flags.push("-Desktop");
    if (o.autostart) flags.push("-AutoStart");
    if (o.ollama) {
      flags.push("-Ollama");
      if (o.model && o.model !== "qwen3:8b") flags.push(`-Model '${o.model}'`);
    }
    if (o.silent) flags.push("-Silent");
  }
  if (!flags.length) return `irm ${SCRIPT_URL} | iex`;
  return `& ([scriptblock]::Create((irm ${SCRIPT_URL}))) ${flags.join(" ")}`;
}

function Toggle({
  checked,
  onChange,
  title,
  hint,
  disabled,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  title: string;
  hint: string;
  disabled?: boolean;
}) {
  return (
    <label
      className={cn(
        "flex cursor-pointer items-start gap-3 rounded-xl border p-4 transition",
        checked ? "border-[#1d5568] bg-[#0b2733]/60" : "border-edge bg-[#0c111a] hover:border-[#2c3a4b]",
        disabled && "pointer-events-none opacity-40",
      )}
    >
      <input
        type="checkbox"
        className="peer sr-only"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span
        className={cn(
          "mt-0.5 grid size-5 shrink-0 place-items-center rounded-md border transition peer-focus-visible:ring-2 peer-focus-visible:ring-cyan",
          checked ? "border-cyan bg-cyan text-[#03121a]" : "border-[#3a4658]",
        )}
      >
        {checked && <Check size={14} strokeWidth={3} />}
      </span>
      <span>
        <span className="block text-[15px] font-semibold">{title}</span>
        <span className="mt-0.5 block text-[13px] leading-snug text-muted">{hint}</span>
      </span>
    </label>
  );
}

function PowerShellMethod() {
  const [o, setO] = useState<Opts>({
    desktop: false,
    autostart: false,
    ollama: false,
    silent: false,
    uninstall: false,
    model: "qwen3:8b",
  });
  const set = <K extends keyof Opts>(k: K, v: Opts[K]) => setO((p) => ({ ...p, [k]: v }));
  const command = useMemo(() => buildCommand(o), [o]);

  function downloadScript() {
    const blob = new Blob([installScript], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "Install-Jarvis.ps1";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[1.1fr_1fr]">
      <div className="card p-6">
        <h3 className="font-display text-xl font-bold tracking-tight">Соберите команду</h3>
        <p className="mt-1 mb-5 text-[15px] text-muted">
          Скрипт скачает свежий релиз, сверит SHA-256 и запустит установщик. Без администратора.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Toggle checked={o.desktop} onChange={(v) => set("desktop", v)} disabled={o.uninstall} title="Ярлык на рабочем столе" hint="Помимо ярлыка в меню «Пуск»" />
          <Toggle checked={o.autostart} onChange={(v) => set("autostart", v)} disabled={o.uninstall} title="Автозапуск с Windows" hint="Jarvis стартует при входе" />
          <Toggle checked={o.ollama} onChange={(v) => set("ollama", v)} disabled={o.uninstall} title="Локальный ИИ (Ollama)" hint="Поставит Ollama и скачает модель, ~5 ГБ" />
          <Toggle checked={o.silent} onChange={(v) => set("silent", v)} title="Тихий режим" hint="Без мастера и вопросов" />
        </div>

        {o.ollama && !o.uninstall && (
          <label className="mt-4 block">
            <span className="text-[13px] text-muted">Модель Ollama</span>
            <input
              value={o.model}
              onChange={(e) => set("model", e.target.value.replace(/[^\w.:/-]/g, ""))}
              spellCheck={false}
              className="mt-1 h-11 w-full rounded-lg border border-edge bg-[#090d14] px-3 font-mono text-sm outline-none focus:border-cyan"
              placeholder="qwen3:8b"
            />
          </label>
        )}

        <button
          type="button"
          onClick={() => set("uninstall", !o.uninstall)}
          className={cn(
            "mt-5 inline-flex cursor-pointer items-center gap-2 text-sm font-medium transition",
            o.uninstall ? "text-[#ff8f8f]" : "text-muted hover:text-white",
          )}
        >
          <Trash2 size={16} />
          {o.uninstall ? "Режим удаления включён. Вернуться к установке" : "Нужно удалить Jarvis?"}
        </button>
      </div>

      <div className="card flex flex-col p-6">
        <h3 className="font-display text-xl font-bold tracking-tight">
          {o.uninstall ? "Команда удаления" : "Откройте PowerShell и вставьте"}
        </h3>
        <p className="mt-1 mb-4 text-[15px] text-muted">
          Нажмите Win, наберите «PowerShell», затем вставьте команду.
        </p>
        <CopyCommand text={command} />

        <div className="mt-5 rounded-xl border border-[#4a3a17] bg-[#2a210b]/50 p-4 text-[13px] leading-relaxed text-[#e5cf94]">
          <div className="mb-1 flex items-center gap-2 font-semibold">
            <TriangleAlert size={15} /> Прежде чем запускать чужой скрипт
          </div>
          Исходный текст ниже можно прочитать и скачать. Скрипт не запрашивает пароли и ключи, а установщик запускает только после проверки SHA-256.
        </div>

        <div className="mt-auto flex flex-wrap items-center gap-3 pt-5">
          <button
            type="button"
            onClick={downloadScript}
            className="inline-flex h-11 cursor-pointer items-center gap-2 rounded-[10px] border border-[#333b49] bg-[#0e131c] px-4 text-sm font-semibold transition hover:border-[#53657c] hover:bg-[#182331]"
          >
            <FileDown size={17} /> Скачать Install-Jarvis.ps1
          </button>
          <span className="text-[13px] text-muted">Запуск из файла:</span>
        </div>
        <CopyCommand
          className="mt-3"
          text="powershell -ExecutionPolicy Bypass -File .\Install-Jarvis.ps1"
          prompt="PS>"
        />
      </div>

      <details className="card group lg:col-span-2">
        <summary className="flex cursor-pointer list-none items-center justify-between p-5 font-semibold">
          <span className="flex items-center gap-2.5">
            <Terminal size={18} className="text-cyan" /> Исходный код Install-Jarvis.ps1
          </span>
          <ChevronDown size={18} className="text-muted transition group-open:rotate-180" />
        </summary>
        <pre className="max-h-[420px] overflow-auto border-t border-edge bg-[#090d14] p-5 font-mono text-xs leading-relaxed text-[#c5d3e6]">
          {installScript}
        </pre>
      </details>
    </div>
  );
}

function SourceMethod() {
  const cmds = [
    "git clone https://github.com/mukhametshin-s/Jarvis.git",
    "cd Jarvis\\Jarvis",
    "py -3.11 -m venv .venv",
    ".\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt",
    ".\\.venv\\Scripts\\python.exe app.py",
  ];
  return (
    <div className="card p-6">
      <h3 className="font-display text-xl font-bold tracking-tight">Для разработчиков</h3>
      <p className="mt-1 mb-5 max-w-3xl text-[15px] leading-relaxed text-muted">
        Нужны Python 3.11 x64 и Microsoft Edge WebView2 Runtime. Данные при таком запуске хранятся в <code className="text-[#d8e6f6]">Jarvis/config/</code>. Консольный режим — <code className="text-[#d8e6f6]">main.py</code> вместо <code className="text-[#d8e6f6]">app.py</code>.
      </p>
      <div className="space-y-2">
        {cmds.map((c) => (
          <CopyCommand key={c} text={c} />
        ))}
      </div>
      <a href={SOURCE_ZIP} className="mt-5 inline-flex items-center gap-2 text-sm font-semibold text-cyan hover:underline">
        <Download size={16} /> Или скачать исходники ZIP
      </a>
    </div>
  );
}

function Verify() {
  const rel = useRelease();
  return (
    <section id="verify" className="border-t border-edge">
      <div className="mx-auto grid w-[min(1140px,90%)] gap-8 py-16 lg:grid-cols-[1fr_1.2fr]">
        <div>
          <span className="grid size-11 place-items-center rounded-xl border border-[#184051] bg-[#0b2733] text-cyan">
            <ShieldCheck size={22} />
          </span>
          <h2 className="mt-4 font-display text-3xl font-bold tracking-tight">Проверьте файл перед запуском</h2>
          <p className="mt-3 leading-relaxed text-muted">
            Сумма SHA-256 подтверждает, что файл скачался целиком и не изменился. Это проверка целостности, а не подпись автора: цифровой подписи у установщика пока нет, поэтому SmartScreen может ругаться.
          </p>
        </div>
        <div className="space-y-4">
          <p className="text-sm text-muted">1. Посчитайте хэш скачанного файла:</p>
          <CopyCommand text="Get-FileHash .\Jarvis-Setup-x64.exe -Algorithm SHA256" />
          <p className="text-sm text-muted">2. Сравните с ожидаемым значением{rel.live ? "" : " для v1.1.0"}:</p>
          {rel.sha256 ? (
            <CopyCommand text={rel.sha256} prompt="SHA" />
          ) : (
            <a
              href={CHECKSUM_URL}
              className="flex items-center justify-between rounded-xl border border-edge bg-[#090d14] px-4 py-3 text-sm hover:border-[#2c3a4b]"
            >
              Открыть Jarvis-Setup-x64.exe.sha256 <ArrowUpRight size={16} className="text-muted" />
            </a>
          )}
          <p className="text-[13px] text-muted">
            Файл <code className="text-[#d8e6f6]">.sha256</code> лежит рядом с установщиком в каждом релизе. Скрипт из вкладки PowerShell сверяет сумму автоматически.
          </p>
        </div>
      </div>
    </section>
  );
}

function After() {
  const items: [ReactNode, string, ReactNode][] = [
    [
      <Mic key="i" size={22} />,
      "Первый запуск",
      <>Откройте Jarvis из меню «Пуск». Разрешите доступ к микрофону для классических приложений и скажите «Пятница, который час?».</>,
    ],
    [
      <Cpu key="i" size={22} />,
      "Подключение ИИ",
      <>В настройках HUD выберите Gemini, OpenRouter или Ollama и нажмите «Тест связи». Для Ollama по умолчанию модель <code className="text-[#d8e6f6]">qwen3:8b</code>, сервер Jarvis запускает сам.</>,
    ],
    [
      <FolderLock key="i" size={22} />,
      "Где хранятся данные",
      <>Настройки, ключи и память лежат в <code className="text-[#d8e6f6]">%APPDATA%\Jarvis</code>. Обновление и переустановка их не затрагивают. Не публикуйте эту папку.</>,
    ],
    [
      <RefreshCw key="i" size={22} />,
      "Обновление",
      <>Запустите новый установщик или команду PowerShell поверх старой версии. Если Jarvis открыт, установщик попросит его закрыть.</>,
    ],
  ];
  return (
    <section id="after" className="border-t border-edge">
      <div className="mx-auto w-[min(1140px,90%)] py-16">
        <h2 className="mb-8 font-display text-3xl font-bold tracking-tight md:text-4xl">После установки</h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {items.map(([icon, title, text]) => (
            <article key={title} className="card p-6">
              <span className="grid size-11 place-items-center rounded-xl border border-[#184051] bg-[#0b2733] text-cyan">{icon}</span>
              <h3 className="mt-5 mb-2 font-display text-lg font-bold tracking-tight">{title}</h3>
              <p className="text-[15px] leading-relaxed text-muted">{text}</p>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}

const FAQ: [string, ReactNode][] = [
  [
    "Windows пишет «Защита Windows предотвратила запуск». Это безопасно?",
    "Установщик пока без цифровой подписи, поэтому SmartScreen считает издателя неизвестным. Сверьте SHA-256 и нажмите «Подробнее» → «Выполнить в любом случае».",
  ],
  [
    "Нужны ли права администратора, Python или Node.js?",
    "Нет. Программа ставится в %LOCALAPPDATA%\\Programs\\Jarvis, всё необходимое уже внутри. Python нужен только для запуска из исходников.",
  ],
  [
    "Что такое WebView2 и зачем он?",
    "Окно HUD рисует Microsoft Edge WebView2 Runtime. На Windows 11 и обновлённой Windows 10 он уже есть. Если нет, установщик скачает его с microsoft.com. В тихом режиме этот шаг пропускается, тогда поставьте WebView2 вручную.",
  ],
  [
    "Как поставить локальный ИИ без облачных ключей?",
    "Во вкладке PowerShell отметьте «Локальный ИИ (Ollama)». Скрипт установит Ollama и скачает модель qwen3:8b (около 5 ГБ). Потом выберите Ollama в настройках HUD.",
  ],
  [
    "Как удалить Jarvis?",
    "«Параметры → Приложения → Jarvis». Удалитель спросит, стирать ли настройки и ключи. Либо команда с флагом -Uninstall из вкладки PowerShell.",
  ],
  [
    "Jarvis не запускается или закрывается",
    "Откройте %APPDATA%\\Jarvis\\jarvis.log: туда пишутся все ошибки. Проверьте, что установлен WebView2 и нет второго запущенного экземпляра в трее.",
  ],
];

function Faq() {
  return (
    <section id="faq" className="border-t border-edge">
      <div className="mx-auto w-[min(860px,90%)] py-16">
        <h2 className="mb-8 font-display text-3xl font-bold tracking-tight md:text-4xl">Частые вопросы</h2>
        <div className="space-y-3">
          {FAQ.map(([q, a]) => (
            <details key={q} className="card group">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-4 p-5 font-semibold">
                {q}
                <ChevronDown size={18} className="shrink-0 text-muted transition group-open:rotate-180" />
              </summary>
              <p className="px-5 pb-5 leading-relaxed text-muted">{a}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}

export default function App() {
  useEffect(() => {
    document.title = "Установщик Jarvis — голосовой ассистент для Windows";
  }, []);
  return (
    <>
      <Header />
      <main>
        <Hero />
        <Methods />
        <Verify />
        <After />
        <Faq />
      </main>
      <footer className="border-t border-edge">
        <div className="mx-auto flex h-24 w-[min(1140px,90%)] items-center justify-between">
          <Brand />
          <a href={REPO_URL} className="flex items-center gap-2 text-sm text-muted transition hover:text-cyan">
            <GithubMark size={16} /> mukhametshin-s/Jarvis
          </a>
        </div>
      </footer>
    </>
  );
}
