import { useEffect, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { highlight } from './globalSearch'

// Les pièces communes aux fenêtres de recherche : la recherche globale (Ctrl+K / ⌘K) et
// les sélecteurs qui en reprennent l'apparence et le clavier (ticket fef44da4, Gael :
// « réutiliser la fenêtre de recherche cmd + K mais avec un filtre uniquement sur les
// éléments possibles »). Elles vivent ici plutôt que dans `GlobalSearchDialog` pour qu'un
// changement d'apparence ou de clavier touche les deux fenêtres à la fois.

export function useDelayed(value: string, delay: number): string {
  const [delayed, setDelayed] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setDelayed(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return delayed
}

/** L'élément choisi après une flèche : la liste boucle d'un bout à l'autre. */
export function stepActive(active: number, step: number, length: number): number {
  if (length === 0) return 0
  return (Math.min(active, length - 1) + step + length) % length
}

// --- Les pictogrammes, par famille de document --------------------------------------------

export type Kind = 'obj' | 'mod' | 'proc' | 'ctr' | 'ref' | 'doc' | 'src' | 'tag' | 'page'

const KIND_PATHS: Record<Kind, ReactNode> = {
  obj: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="1.5" />
      <path d="M3 9.5h18" />
    </>
  ),
  mod: (
    <>
      <circle cx="6" cy="7" r="2.5" />
      <circle cx="18" cy="7" r="2.5" />
      <circle cx="12" cy="18" r="2.5" />
      <path d="M8.5 7h7M7.3 9.2l3.5 6.6M16.7 9.2l-3.5 6.6" />
    </>
  ),
  proc: <path d="M3 8.5h10V5l8 7-8 7v-3.5H3z" />,
  ctr: (
    <path d="M9 4C7 4 6.5 5 6.5 7v2.5C6.5 11 5.5 12 4 12c1.5 0 2.5 1 2.5 2.5V17c0 2 .5 3 2.5 3M15 4c2 0 2.5 1 2.5 3v2.5c0 1.5 1 2.5 2.5 2.5-1.5 0-2.5 1-2.5 2.5V17c0 2-.5 3-2.5 3" />
  ),
  ref: (
    <>
      <path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z" />
      <path d="M5 19.5A1.5 1.5 0 0 0 6.5 21H19M9 8h6" />
    </>
  ),
  doc: (
    <>
      <path d="M6 3h8l4 4v14H6z" />
      <path d="M14 3v4h4M9 12h6M9 16h6" />
    </>
  ),
  src: (
    <>
      <ellipse cx="12" cy="6" rx="7" ry="2.5" />
      <path d="M5 6v12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5V6M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5" />
    </>
  ),
  tag: (
    <>
      <path d="M3 12V4h8l10 10-8 8z" />
      <circle cx="7.5" cy="8.5" r="1.5" />
    </>
  ),
  page: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="1.5" />
      <path d="M3 8h18M7 12h6" />
    </>
  ),
}

const KIND_OF: Record<string, Kind> = {
  carto_objet: 'obj',
  carto_type: 'obj',
  carto_modele: 'mod',
  sequence: 'mod',
  processus: 'proc',
  decision: 'proc',
  theme: 'doc',
  theme_document: 'doc',
  contrat: 'ctr',
  contrat_document: 'ctr',
  referentiel_modele: 'ref',
  referentiel_valeur: 'ref',
  definition: 'ref',
  documentation: 'doc',
  source: 'src',
  domaine: 'src',
  dataset: 'src',
  tag: 'tag',
  classification: 'tag',
  certification: 'tag',
}

/** La famille d'un type de document ; un type inconnu se montre comme un document. */
export function kindOf(documentType: string | undefined): Kind {
  return KIND_OF[documentType ?? ''] ?? 'doc'
}

export function KindIcon({ kind, large }: { kind: Kind; large?: boolean }) {
  return (
    <span className={`gs-ic gs-k-${kind}${large ? ' gs-ic-large' : ''}`} aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        {KIND_PATHS[kind]}
      </svg>
    </span>
  )
}

/** Le texte, les mots cherchés (hors mots niés) mis en évidence. */
export function Highlighted({ text, query }: { text: string; query: string }) {
  return (
    <>
      {highlight(text, query).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
    </>
  )
}

/** La loupe devant le champ. */
export function SearchFieldIcon() {
  return (
    <svg className="gs-field-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="M15.5 15.5L21 21" />
    </svg>
  )
}

/** Une touche et ce qu'elle fait, au pied de la fenêtre. */
export function KeyHint({ keys, label }: { keys: string[]; label: string }) {
  return (
    <span>
      {keys.map((key) => (
        <kbd key={key} className="gs-kbd">
          {key}
        </kbd>
      ))}
      {label}
    </span>
  )
}

/**
 * Le fond et la fenêtre : un clic sur le fond ferme, Échap ferme (le focus revient à ce
 * qui l'a ouverte), Tab revient au champ (le clavier ne sort pas de la fenêtre).
 *
 * `containKeys` : les touches ne remontent pas aux écrans qui contiennent la fenêtre. Un
 * sélecteur ouvert depuis une fiche en a besoin (Entrée ou les flèches y ont d'autres
 * usages) ; la recherche globale, posée à la racine de l'application, n'en a pas besoin et
 * garde son comportement d'origine.
 */
export function SearchPanel({
  label,
  className,
  input,
  onClose,
  containKeys = false,
  children,
}: {
  label: string
  className?: string
  input: RefObject<HTMLInputElement | null>
  onClose: (restoreFocus: boolean) => void
  containKeys?: boolean
  children: ReactNode
}) {
  const onPanelKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      onClose(true)
      return
    }
    if (e.key === 'Tab' && e.target !== input.current) {
      // Le clavier reste dans la fenêtre : Tab revient au champ.
      e.preventDefault()
      input.current?.focus()
    }
    if (containKeys) e.stopPropagation()
  }
  return (
    <div className="gs-backdrop" onMouseDown={() => onClose(true)}>
      <div
        className={`gs-panel${className ? ` ${className}` : ''}`}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onPanelKey}
      >
        {children}
      </div>
    </div>
  )
}
