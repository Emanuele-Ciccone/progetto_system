// Marchio dell'app: lettera su quadrato blu + nome
export function Wordmark({ inverted = false, subtitle = true }: { inverted?: boolean; subtitle?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span
        aria-hidden="true"
        className={`grid place-items-center w-7 h-7 rounded-lg text-[13px] font-semibold ${
          inverted ? 'bg-white text-night' : 'bg-brand text-white'
        }`}
      >
        A
      </span>
      <span className="text-[15px] font-semibold tracking-tight whitespace-nowrap">
        AROL
        {subtitle && (
          <span className={`font-normal ${inverted ? 'text-night-ink' : 'text-ink-subtle'}`}> Fleet Assistant</span>
        )}
      </span>
    </div>
  );
}
