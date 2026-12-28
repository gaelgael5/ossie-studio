import { useTranslation } from 'react-i18next'
import type { ConnectionOwner } from '../apiClient'

// Ticket afb659c1 : l'administrateur global, qui voit les connexions personnelles de tout
// le monde, les filtre par propriétaire ou par espace.

interface Filtered {
  owner?: ConnectionOwner
  owner_id?: string
  owner_label?: string
  space_id?: string | null
  space_name?: string
  needs_space?: boolean
}

export interface ConnectionFilterValue {
  owner: string
  space: string
}

export const NO_FILTER: ConnectionFilterValue = { owner: '', space: '' }

// Valeur du choix « à rattacher » : aucun identifiant d'espace ne la prend.
const UNATTACHED = 'unattached'

const ownerKey = (c: Filtered) => (c.owner === 'person' ? (c.owner_id ?? '') : (c.owner ?? ''))
const spaceKey = (c: Filtered) => c.space_id ?? (c.needs_space ? UNATTACHED : '')

export function matchesFilter(c: Filtered, filter: ConnectionFilterValue): boolean {
  return (
    (!filter.owner || ownerKey(c) === filter.owner) && (!filter.space || spaceKey(c) === filter.space)
  )
}

/** Les deux listes de choix, tirées des connexions de la page. */
export function ConnectionFilter({
  connections,
  value,
  onChange,
}: {
  connections: Filtered[]
  value: ConnectionFilterValue
  onChange: (value: ConnectionFilterValue) => void
}) {
  const { t } = useTranslation()
  const owners = new Map<string, string>()
  const spaces = new Map<string, string>()
  for (const c of connections) {
    if (c.owner) {
      owners.set(ownerKey(c), c.owner === 'person' ? (c.owner_label ?? '') : t(`connectionOwner_${c.owner}`))
    }
    const space = spaceKey(c)
    if (space) spaces.set(space, space === UNATTACHED ? t('connectionNeedsSpace') : (c.space_name ?? ''))
  }
  const select = (key: keyof ConnectionFilterValue, label: string, choices: Map<string, string>) => (
    <div className="field">
      <label className="field-label" htmlFor={`connection-filter-${key}`}>
        {label}
      </label>
      <select
        id={`connection-filter-${key}`}
        className="select"
        value={value[key]}
        onChange={(e) => onChange({ ...value, [key]: e.target.value })}
      >
        <option value="">{t('connectionFilterAll')}</option>
        {[...choices]
          .sort((a, b) => a[1].localeCompare(b[1]))
          .map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
      </select>
    </div>
  )
  return (
    <div className="row">
      {select('owner', t('connectionFilterOwner'), owners)}
      {select('space', t('connectionSpaceLabel'), spaces)}
    </div>
  )
}
