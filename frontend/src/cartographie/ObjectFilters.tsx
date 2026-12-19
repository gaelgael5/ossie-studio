import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { CartoObjectColumn, CartoTypeSummary } from '../apiClient'
import { DisplayIcons, DisplayValue, type DisplaySettings } from '../propertyGrid/display'
import type { Schema } from '../propertyGrid/controls'
import {
  BASE_KEY,
  BASE_NAME,
  BASE_TYPE,
  type Condition,
  type Kind,
  type Op,
  needsValue,
  opsFor,
} from './objectFilters'

// Les fenêtres « Colonnes » et « Filtres » de la vue Objets et les pastilles des filtres
// actifs (ticket 7cbf87be). Les propriétés et leurs valeurs viennent d'une seule lecture
// (`objets-colonnes`), faite seulement quand une colonne ou un filtre est utilisé.

export function useObjectColumns(spaceId: string, branchId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['carto-object-columns', spaceId, branchId],
    queryFn: () => api.getCartoObjectColumns(spaceId, branchId),
    // Une réponse incomplète (ancien serveur) vaut « aucune propriété » plutôt qu'une erreur.
    select: (d) => ({ properties: d.properties ?? [], values: d.values ?? {}, icons: d.icons ?? {}, labels: d.labels ?? {} }),
    enabled,
  })
}

export interface Choice {
  name: string
  title: string
  kind: Kind
  /** Valeurs proposées pour « est parmi » (énumération, ou types pour « Type »). */
  options?: { value: string; label: string }[]
}

/** Les propriétés proposées aux filtres : Nom, Clé et Type, puis celles des types. */
export function choices(t: TFunction, properties: CartoObjectColumn[], types: CartoTypeSummary[]): Choice[] {
  return [
    { name: BASE_NAME, title: t('cartoName'), kind: 'text' },
    { name: BASE_KEY, title: t('cartoKey'), kind: 'text' },
    { name: BASE_TYPE, title: t('cartoObjectType'), kind: 'list', options: types.map((ty) => ({ value: ty.slug, label: ty.title })) },
    ...propertyChoices(properties),
  ]
}

/** Les propriétés ajoutées seules, sans Nom, Clé ni Type : la liste du glossaire
 *  (ticket ab5251cb) a déjà sa recherche et son filtre par domaine. */
export function propertyChoices(properties: CartoObjectColumn[]): Choice[] {
  return properties.map((p) => ({
    name: p.name,
    title: p.title,
    kind: p.kind,
    options: p.enum ? p.enum.map((v) => ({ value: String(v), label: String(v) })) : undefined,
  }))
}

export function describe(t: TFunction, c: Condition, all: Choice[]): string {
  const choice = all.find((x) => x.name === c.prop)
  const label = (v: string) => choice?.options?.find((o) => o.value === v)?.label ?? v
  const value =
    c.op === 'in'
      ? (c.values ?? []).map(label).join(', ')
      : c.op === 'between'
        ? `${c.value ?? ''} – ${c.to ?? ''}`
        : needsValue(c.op)
          ? (c.value ?? '')
          : ''
  return [choice?.title ?? c.prop, t(`cartoFilterOp_${c.op}`), value].filter(Boolean).join(' ')
}

export function ColumnsMenu({
  properties,
  columns,
  typeTitles,
  onChange,
}: {
  properties: CartoObjectColumn[] | undefined
  columns: string[]
  /** Absent : pas de types à nommer (liste du glossaire, ticket ab5251cb). */
  typeTitles?: Map<string, string>
  onChange: (columns: string[]) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <div className="menu-anchor">
      <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {t('cartoColumns')}
        {columns.length > 0 ? ` (${columns.length})` : ''}
      </button>
      {open ? (
        <div className="menu-popover stack stack-tight" role="group" aria-label={t('cartoColumns')}>
          {!properties ? <p className="muted small">{t('loading')}</p> : null}
          {(properties ?? []).map((p) => (
            <label key={p.name} className="row small">
              <input
                type="checkbox"
                checked={columns.includes(p.name)}
                onChange={(e) => onChange(e.target.checked ? [...columns, p.name] : columns.filter((c) => c !== p.name))}
              />
              {p.title}{' '}
              {p.types.length > 0 ? <span className="muted">({p.types.map((ty) => typeTitles?.get(ty) ?? ty).join(', ')})</span> : null}
            </label>
          ))}
        </div>
      ) : null}
    </div>
  )
}

export function FilterEditor({
  all,
  suggest,
  onAdd,
}: {
  all: Choice[] | undefined
  /** Les valeurs déjà présentes d'une propriété, proposées à la saisie. Une fonction
   *  plutôt que la liste des objets : la liste du glossaire (ticket ab5251cb) la reprend
   *  avec ses définitions. */
  suggest: (prop: string) => string[]
  onAdd: (c: Condition) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [prop, setProp] = useState('')
  const [op, setOp] = useState<Op>('contains')
  const [value, setValue] = useState('')
  const [to, setTo] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const choice = all?.find((c) => c.name === prop)
  const ops = choice ? opsFor(choice.kind) : []
  const options = choice?.options ?? (choice ? suggest(prop).map((v) => ({ value: v, label: v })) : [])
  const pickProp = (name: string) => {
    setProp(name)
    const next = all?.find((c) => c.name === name)
    setOp(next ? (opsFor(next.kind)[0] as Op) : 'contains')
    setValue('')
    setTo('')
    setPicked([])
  }
  const ready = choice && (op === 'in' ? picked.length > 0 : !needsValue(op) || (value !== '' && (op !== 'between' || to !== '')))
  const inputType = choice?.kind === 'number' ? 'number' : choice?.kind === 'date' ? 'date' : 'text'
  return (
    <div className="menu-anchor">
      <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {t('cartoFilters')}
      </button>
      {open ? (
        <div className="menu-popover stack stack-tight carto-filter-editor" role="group" aria-label={t('cartoFilters')}>
          {!all ? <p className="muted small">{t('loading')}</p> : null}
          <select className="select" aria-label={t('cartoFilterProperty')} value={prop} onChange={(e) => pickProp(e.target.value)}>
            <option value="">{t('cartoFilterChoose')}</option>
            {(all ?? []).map((c) => (
              <option key={c.name} value={c.name}>
                {c.title}
              </option>
            ))}
          </select>
          {choice ? (
            <select className="select" aria-label={t('cartoFilterOperator')} value={op} onChange={(e) => setOp(e.target.value as Op)}>
              {ops.map((o) => (
                <option key={o} value={o}>
                  {t(`cartoFilterOp_${o}`)}
                </option>
              ))}
            </select>
          ) : null}
          {choice && op === 'in' ? (
            <div className="stack stack-tight carto-filter-options">
              {options.map((o) => (
                <label key={o.value} className="row small">
                  <input
                    type="checkbox"
                    checked={picked.includes(o.value)}
                    onChange={(e) => setPicked(e.target.checked ? [...picked, o.value] : picked.filter((x) => x !== o.value))}
                  />
                  {o.label}
                </label>
              ))}
            </div>
          ) : null}
          {choice && op !== 'in' && needsValue(op) ? (
            <>
              <input
                className="input"
                type={inputType}
                aria-label={t('cartoFilterValue')}
                list="carto-filter-values"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
              {op === 'between' ? (
                <input className="input" type={inputType} aria-label={t('cartoFilterTo')} value={to} onChange={(e) => setTo(e.target.value)} />
              ) : null}
              <datalist id="carto-filter-values">
                {options.map((o) => (
                  <option key={o.value} value={o.value} />
                ))}
              </datalist>
            </>
          ) : null}
          <div className="row">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={!ready}
              onClick={() => {
                onAdd({ prop, op, ...(op === 'in' ? { values: picked } : needsValue(op) ? { value, ...(op === 'between' ? { to } : {}) } : {}) })
                pickProp('')
                setOpen(false)
              }}
            >
              {t('cartoFilterAdd')}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  )
}

export function FilterChips({ conditions, all, onRemove }: { conditions: Condition[]; all: Choice[]; onRemove: (index: number) => void }) {
  const { t } = useTranslation()
  if (conditions.length === 0) return null
  return (
    <div className="row carto-filter-chips" aria-label={t('cartoFiltersActive')}>
      {conditions.map((c, i) => {
        const text = describe(t, c, all)
        return (
          <span key={`${c.prop}-${i}`} className="curation-chip active">
            {text}{' '}
            <button type="button" className="btn-link" aria-label={t('cartoFilterRemove', { filter: text })} onClick={() => onRemove(i)}>
              ×
            </button>
          </span>
        )
      })}
    </div>
  )
}

/** La cellule d'une colonne ajoutée : le rendu des grilles de propriétés. */
export function ColumnCell({ column, value, label }: { column: CartoObjectColumn | undefined; value: unknown; label?: string }) {
  if (!column) return null
  // `label` : le label du référentiel lié (ticket 16802124), affiché à la place de la
  // valeur ; filtre et tri gardent la valeur (la clé enregistrée).
  return <DisplayValue schema={column.schema as Schema} value={value} display={(column.display ?? {}) as DisplaySettings} compact shownLabel={label} />
}

export { DisplayIcons }
