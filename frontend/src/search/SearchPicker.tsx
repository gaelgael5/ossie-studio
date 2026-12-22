import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { isComposing } from '../keyboard'
import { matchesBooleanQuery, parseBooleanQuery } from './booleanQuery'
import { Highlighted, KeyHint, KindIcon, SearchFieldIcon, SearchPanel, stepActive, type Kind } from './SearchPanel'

/** Un élément proposé : son nom, sa ligne de détail, et les textes où la recherche le trouve. */
export interface PickerItem {
  id: string
  name: string
  /** Les détails sous le nom (clé, format…), séparés par « · » ; les vides sont omis. */
  meta: (string | null | undefined)[]
  /** Les textes cherchés en plus du nom (clé, domaine, propriétaire…). */
  searchable: (string | null | undefined)[]
  /** Une description (Markdown) ; montrée, en texte simple et tronquée, sur la ligne
   *  survolée ou choisie au clavier. Absente ou vide : rien. */
  description?: string | null
}

/** Longueur montrée d'une description : quelques lignes, la liste reste lisible. */
const DESCRIPTION_MAX = 280

/** Le texte d'une description Markdown, sans sa syntaxe, sur une ligne, tronqué. Un rendu
 *  simple suffit : la ligne est un aperçu, la fiche de l'élément montre le rendu complet. */
export function descriptionExcerpt(markdown: string | null | undefined, max = DESCRIPTION_MAX): string {
  if (!markdown) return ''
  const text = markdown
    .replace(/```[^\n]*\n?/g, ' ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, '')
    .replace(/(\*\*|\*|`|~~)/g, '')
    // `_` seulement autour d'un mot : un identifiant `snake_case` garde les siens.
    .replace(/(^|[^\p{L}\p{N}_])(__?)([^_]+?)\2(?=[^\p{L}\p{N}_]|$)/gu, '$1$3')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text
}

/**
 * Un choix parmi une liste fermée, dans la fenêtre de la recherche globale (ticket
 * fef44da4, Gael : « réutiliser la fenêtre de recherche cmd + K mais avec un filtre
 * uniquement sur les éléments possibles ») : même fond, même champ, mêmes lignes, mêmes
 * touches (flèches, Entrée choisit, Échap ou clic dehors ferme sans rien choisir), mêmes
 * opérateurs (`& | ! ( ) "…"`) et mots mis en évidence.
 *
 * Ce qui diffère de Ctrl+K, et pourquoi : la liste est connue de l'écran, le filtre est
 * donc local et immédiat (pas de délai de frappe ni d'appel au serveur) ; pas de puces de
 * section ni d'aperçu, puisqu'il n'y a qu'une sorte d'élément et qu'on choisit sans ouvrir.
 * Champ vide : tous les éléments, rangés par nom.
 *
 * Rendue dans `document.body` : ouverte depuis un inspecteur ou un panneau, un ancêtre
 * transformé ou flouté retiendrait sinon le fond `position: fixed` dans ses bords.
 */
export function SearchPicker({
  title,
  placeholder,
  kind,
  items,
  loading = false,
  failed = false,
  emptyText,
  pickLabel,
  onPick,
  onClose,
}: {
  title: string
  placeholder: string
  kind: Kind
  items: PickerItem[]
  loading?: boolean
  failed?: boolean
  /** Le message quand rien n'est proposable, champ vide. */
  emptyText: string
  /** Ce que fait Entrée (« ajouter »…), au pied de la fenêtre. */
  pickLabel: string
  onPick: (id: string) => void
  onClose: (restoreFocus: boolean) => void
}) {
  const { t } = useTranslation()
  const listId = useId()
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const typed = query.trim()

  useEffect(() => {
    input.current?.focus()
  }, [])

  const rows = useMemo(() => {
    const expression = parseBooleanQuery(typed)
    return items
      .filter((item) => !expression || matchesBooleanQuery(expression, [item.name, ...item.searchable]))
      .sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id))
  }, [items, typed])
  const current = rows.length > 0 ? rows[Math.min(active, rows.length - 1)] : undefined

  // Une autre saisie : le premier élément est choisi.
  useEffect(() => {
    setActive(0)
  }, [typed])

  useEffect(() => {
    if (!current) return
    document.getElementById(`${listId}-${current.id}`)?.scrollIntoView?.({ block: 'nearest' })
  }, [current, listId])

  const pick = (id: string | undefined) => {
    if (id === undefined) return
    onPick(id)
  }

  const onFieldKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (isComposing(e)) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const step = e.key === 'ArrowDown' ? 1 : -1
      setActive((a) => stepActive(a, step, rows.length))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      pick(current?.id)
    } else if (e.key === 'Tab') {
      // Pas de puces à parcourir : Tab ne quitte pas le champ.
      e.preventDefault()
    }
  }

  const note = failed
    ? t('gsFailed')
    : loading && items.length === 0
      ? t('gsSearching')
      : items.length === 0
        ? emptyText
        : rows.length === 0
          ? t('gsNothing', { query: typed })
          : null

  return createPortal(
    <SearchPanel label={title} className="gs-picker" input={input} onClose={onClose} containKeys>
      <div className="gs-field">
        <SearchFieldIcon />
        <input
          ref={input}
          className="gs-input"
          type="text"
          role="combobox"
          aria-expanded={rows.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={current ? `${listId}-${current.id}` : undefined}
          aria-label={title}
          placeholder={placeholder}
          title={t('searchSyntaxHint')}
          value={query}
          spellCheck={false}
          autoComplete="off"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onFieldKey}
        />
        {items.length > 0 ? (
          <span className="gs-count" role="status">
            {t('gsCount', { count: rows.length })}
          </span>
        ) : null}
        <kbd className="gs-kbd">{t('gsEsc')}</kbd>
      </div>
      <div className="gs-list gs-list-only" id={listId} role="listbox" aria-label={title}>
        {note ? <p className={`gs-note${failed ? ' gs-error' : ''}`}>{note}</p> : null}
        {!typed && items.length > 0 ? <p className="gs-note">{t('searchSyntaxHint')}</p> : null}
        {rows.map((item, index) => {
          const on = current?.id === item.id
          // La description (Gael : « quand on passe la souris sur un contrat il faut afficher
          // la description dessus ») : la ligne survolée devient la ligne choisie, la même
          // place sert donc à la souris et au clavier ; l'info-bulle la garde aussi.
          const description = descriptionExcerpt(item.description)
          return (
            <div
              key={item.id}
              id={`${listId}-${item.id}`}
              role="option"
              aria-selected={on}
              title={description || undefined}
              className={`gs-row${on ? ' on' : ''}`}
              onMouseMove={() => (index !== active ? setActive(index) : undefined)}
              onClick={() => pick(item.id)}
            >
              <KindIcon kind={kind} />
              <div className="gs-row-text">
                <div className="gs-t">
                  <Highlighted text={item.name} query={typed} />
                </div>
                <div className="gs-m">
                  <Highlighted text={item.meta.filter(Boolean).join(' · ')} query={typed} />
                </div>
                {on && description ? <div className="gs-d">{description}</div> : null}
              </div>
            </div>
          )
        })}
      </div>
      <div className="gs-foot">
        <KeyHint keys={['↑', '↓']} label={t('gsKeyChoose')} />
        <KeyHint keys={['↵']} label={pickLabel} />
        <KeyHint keys={[t('gsEsc')]} label={t('gsKeyClose')} />
      </div>
    </SearchPanel>,
    document.body,
  )
}
