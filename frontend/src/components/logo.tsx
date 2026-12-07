export function Logo({ className }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 font-semibold tracking-tight ${className ?? ""}`}>
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden>
        <rect width="32" height="32" rx="8" fill="#4f46e5" />
        <path d="M9 22V10h6.5a6 6 0 0 1 0 12zm4-3.5h2.4a2.5 2.5 0 0 0 0-5H13z" fill="#fff" />
        <circle cx="23" cy="11" r="2.2" fill="#a5b4fc" />
      </svg>
      DevPilot <span className="text-accent">AI</span>
    </span>
  );
}
