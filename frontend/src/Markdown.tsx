import type { ReactNode } from 'react';

// Markdown minimo delle risposte: **grassetto**, elenchi puntati e numerati, titoli #,
// citazioni del manuale "[17478_manual_EN.pdf p.23]" o "[... p.140, p.141]" come link alla pagina.
// Limite noto: niente tabelle, link o elenchi annidati (le risposte dell'orchestrator non li usano);
// se compaiono, passare a react-markdown.

const TOKEN = /(\*\*[^*]+\*\*|\[[^\]\s]+\.pdf\s+pp?\.[^\]]*\])/g;
const CITATION = /^\[([^\]\s]+\.pdf)\s+(pp?\..*)\]$/;

type OnCite = (page: number) => void;

function inline(text: string, onCite?: OnCite): ReactNode[] {
  // React fa l'escape del testo: nessun HTML del modello arriva al DOM
  return text.split(TOKEN).map((part, i) => {
    if (part.length > 4 && part.startsWith('**') && part.endsWith('**')) {
      return <strong key={i}>{inline(part.slice(2, -2), onCite)}</strong>;
    }
    const cite = part.match(CITATION);
    if (cite && onCite) {
      const pages = [...new Set(cite[2].match(/\d+/g)?.map(Number) ?? [])];
      return (
        <span key={i} className="whitespace-nowrap">
          {pages.map((page) => (
            <button
              key={page}
              type="button"
              onClick={() => onCite(page)}
              title={`${cite[1]}, pagina ${page}`}
              className="mx-0.5 px-2 py-px rounded-full text-xs font-medium align-baseline bg-brand-soft text-brand hover:bg-brand/15 cursor-pointer"
            >
              p. {page}
            </button>
          ))}
        </span>
      );
    }
    return part;
  });
}

export function Markdown({ text, onCite }: { text: string; onCite?: OnCite }) {
  const blocks: ReactNode[] = [];
  let items: string[] = [];
  let ordered = false;

  const flushList = () => {
    if (items.length === 0) return;
    const Tag = ordered ? 'ol' : 'ul';
    blocks.push(
      <Tag key={blocks.length} className={`${ordered ? 'list-decimal' : 'list-disc'} pl-5 space-y-1`}>
        {items.map((it, i) => (
          <li key={i}>{inline(it, onCite)}</li>
        ))}
      </Tag>
    );
    items = [];
  };

  for (const line of text.split('\n')) {
    const bullet = line.match(/^\s*[*-]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    const item = bullet ?? numbered;
    if (item) {
      if (items.length > 0 && ordered !== !bullet) flushList();
      ordered = !bullet;
      items.push(item[1]);
      continue;
    }
    flushList();
    if (!line.trim()) continue;
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    blocks.push(
      <p key={blocks.length} className={heading ? 'font-semibold' : undefined}>
        {inline(heading ? heading[1] : line, onCite)}
      </p>
    );
  }
  flushList();

  return <div className="space-y-2 break-words">{blocks}</div>;
}
