import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isComposing } from '../keyboard'
import { asciiLower } from '../slug'
import { enumLabel, enumOf, isEmpty } from './controls'
import type { Schema } from './controls'

// Choix dans une longue liste rangée par groupes (Gael, 04/12/2026, champ « Objet de la
// cartographie » d'un diagramme de séquence : « il faudrait qu'en en-tête on ait un filtre,
// et dans la liste que ce soit une arborescence par type d'objet »). Le schéma porte ses
// groupes dans `x-groups` (valeur → libellé du groupe) : la grille montre alors ce sélecteur
// au lieu d'une liste déroulante. Une valeur sans groupe est rangée en tête, hors groupe.

/** Groupes du schéma, s'il en déclare (`x-groups`). */
export function groupsOf(schema: Schema | undefined): Record<string, string> | null {
  const groups = schema?.['x-groups']
  return groups && typeof groups === 'object' && !Array.isArray(groups) ? (groups as Record<string, string>) : null
}

interface Group {
  label: string
  options: unknown[]
}

/** Les options rangées par groupe (groupes par libellé, options dans l'ordre du schéma),
 * filtrées sans casse ni accents sur le libellé de l'option ou de son groupe. */
export function groupOptions(schema: Schema, query: string): { loose: unknown[]; groups: Group[] } {
  const groups = groupsOf(schema) ?? {}
  const needle = asciiLower(query.trim())
  const loose: unknown[] = []
  const byLabel = new Map<string, Group>()
  for (const option of enumOf(schema) ?? []) {
    const group = groups[String(option)]
    const text = asciiLower(`${enumLabel(schema, option)} ${group ?? ''}`)
    if (needle && !text.includes(needle)) continue
    if (!group) {
      loose.push(option)
      continue
    }
    const found = byLabel.get(group)
    if (found) found.options.push(option)
    else byLabel.set(group, { label: group, options: [option] })
  }
  const sorted = [...byLabel.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }))
  return { loose, groups: sorted }
}

/** Le clic garde le focus dans le filtre : la grille referme l'éditeur quand le focus le
 * quitte, et Safari ne donne pas le focus à un bouton cliqué. */
function keepFocus(e: { preventDefault: () => void }) {
  e.preventDefault()
}

export function GroupedPicker({
  schema,
  value,
  label,
  required,
  unset,
  onChoose,
}: {
  schema: Schema
  value: unknown
  label: string
  required: boolean
  unset: string
  onChoose: (next: unknown) => void
}) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  // Ouvert d'office : le groupe de la valeur actuelle ; une saisie ouvre tous les groupes trouvés.
  const current = groupsOf(schema)?.[String(value)]
  const [opened, setOpened] = useState<Set<string>>(() => new Set(current ? [current] : []))
  const { loose, groups } = groupOptions(schema, query)
  const searching = query.trim() !== ''
  const first = [...loose, ...groups.flatMap((g) => g.options)][0]
  const toggle = (group: string) =>
    setOpened((prev) => {
      const next = new Set(prev)
      if (next.has(group)) next.delete(group)
      else next.add(group)
      return next
    })
  const option = (o: unknown) => (
    <li key={String(o)}>
      <button
        type="button"
        role="option"
        aria-selected={o === value}
        className={`pg-picker-option${o === value ? ' selected' : ''}`}
        onMouseDown={keepFocus}
        onClick={() => onChoose(o)}
      >
        {enumLabel(schema, o)}
      </button>
    </li>
  )
  return (
    <div className="pg-picker" role="group" aria-label={label}>
      <input
        className="input pg-input"
        type="search"
        autoFocus
        aria-label={t('pgPickerFilter', { name: label })}
        placeholder={t('pgPickerFilterPlaceholder')}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          // Échap : la grille annule et referme (son propre gestionnaire). Entrée choisit le
          // premier résultat d'une recherche, sauf pendant une composition (ticket
          // f54b76a5) : elle y valide les caractères, action par défaut laissée.
          if (isComposing(e)) return
          if (e.key === 'Enter' && searching && first !== undefined) {
            e.preventDefault()
            onChoose(first)
          }
        }}
      />
      <div className="pg-picker-list" role="listbox" aria-label={label}>
        {!required && !searching ? (
          <ul className="list-plain">
            <li>
              <button
                type="button"
                role="option"
                aria-selected={isEmpty(value)}
                className={`pg-picker-option${isEmpty(value) ? ' selected' : ''}`}
                onMouseDown={keepFocus}
                onClick={() => onChoose(undefined)}
              >
                {unset}
              </button>
            </li>
          </ul>
        ) : null}
        {loose.length > 0 ? <ul className="list-plain">{loose.map(option)}</ul> : null}
        {groups.map((group) => {
          const open = searching || opened.has(group.label)
          return (
            <div key={group.label} className="pg-picker-group">
              <button
                type="button"
                className="pg-picker-group-head"
                aria-expanded={open}
                onMouseDown={keepFocus}
                onClick={() => toggle(group.label)}
              >
                <span aria-hidden="true">{open ? '▾' : '▸'}</span> {group.label}{' '}
                <span className="muted small">{group.options.length}</span>
              </button>
              {open ? <ul className="list-plain pg-picker-options">{group.options.map(option)}</ul> : null}
            </div>
          )
        })}
        {searching && loose.length === 0 && groups.length === 0 ? (
          <p className="muted small">{t('pgPickerNone')}</p>
        ) : null}
      </div>
    </div>
  )
}
