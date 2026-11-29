import { type KeyboardEvent, type ReactNode, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoCategories } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { SchemaFields } from '../referentiels/ValuePanel'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { type Schema, itemsOf, kindOf, parseInput, shown } from '../referentiels/valueRules'
import { FoldedZone, isEmpty, requiredOf, visibleProperties } from './FoldedProperties'
import type { Props } from './FoldedProperties'

// Fiche d'un objet en « property grid » (ticket 83c2cf15, epic « Property grid »).
// Gael : « des composants permettant d'afficher des objets en mode propertygrid, un
// peu sexy » ; « le mode lecture d'abord est bien ». Une version façon Leva a été
// jugée « un peu grossière » : densité et couleurs sobres, la couleur primaire
// seulement pour le focus, la sélection et la valeur modifiée.
//
// - Sections = catégories du type (fichier d'extension, ticket fc3d76ee), dans
//   l'ordre du fichier ; « Sans catégorie » en dernier ; section vide masquée. Les
//   attributs propres au type ArchiMate (sens d'un accès…) ouvrent la fiche dans
//   leur propre section : ils ne se catégorisent pas.
// - Lecture d'abord : nom en chasse fixe, valeur en texte, aucune bordure au repos.
//   Un clic (ou Entrée) ouvre le champ sur cette ligne seulement ; Échap le referme
//   en rendant la valeur d'avant ; quitter la ligne le referme en gardant la saisie.
// - Le contrôle se déduit du schéma (choiceOf) ; les propriétés complexes (objet,
//   tableau d'objets) gardent le formulaire des référentiels, toujours ouvert.
// - Repli des facultatives vides : règle inchangée (FoldedProperties).
// Choix : composant maison plutôt que JSON Forms. Les règles tiennent en une
// fonction de choix et une poignée de contrôles ; une dépendance de rendu piloté
// par schéma aurait demandé autant de rendus maison pour obtenir cette densité.

/** Le contrôle d'une propriété, déduit de son schéma. */
export type Choice =
  | { kind: 'segmented'; options: unknown[] }
  | { kind: 'select'; options: unknown[] }
  | { kind: 'scale'; min: number; max: number }
  | { kind: 'number'; integer: boolean }
  | { kind: 'switch' }
  | { kind: 'chips'; items: Schema | undefined }
  | { kind: 'date' }
  | { kind: 'color' }
  | { kind: 'textarea' }
  | { kind: 'text' }
  | { kind: 'complex' }

/** Au-delà de ce nombre de valeurs, une énumération passe en liste déroulante. */
const SEGMENTED_MAX = 4
/** Une échelle couvre au plus ce nombre de valeurs entières. */
const SCALE_MAX = 10
/** Au-delà de cette longueur permise, un texte s'édite dans une zone de texte. */
const LONG_TEXT = 200

function isColor(schema: Schema | undefined): boolean {
  return schema?.format === 'color' || schema?.['x-format'] === 'color'
}

export function choiceOf(schema: Schema | undefined): Choice {
  const kind = kindOf(schema)
  if (kind === 'enum') {
    const options = (schema?.enum as unknown[]) ?? []
    return options.length <= SEGMENTED_MAX ? { kind: 'segmented', options } : { kind: 'select', options }
  }
  if (kind === 'integer') {
    const min = schema?.minimum
    const max = schema?.maximum
    if (typeof min === 'number' && typeof max === 'number' && max >= min && max - min + 1 <= SCALE_MAX) {
      return { kind: 'scale', min, max }
    }
    return { kind: 'number', integer: true }
  }
  if (kind === 'number') return { kind: 'number', integer: false }
  if (kind === 'boolean') return { kind: 'switch' }
  if (kind === 'array') {
    const items = itemsOf(schema)
    const inner = kindOf(items)
    return inner === 'object' || inner === 'array' || inner === 'unknown' ? { kind: 'complex' } : { kind: 'chips', items }
  }
  if (kind === 'date') return { kind: 'date' }
  if (kind === 'string') {
    if (isColor(schema)) return { kind: 'color' }
    const max = schema?.maxLength
    if (schema?.format === 'textarea' || schema?.['x-multiline'] === true || (typeof max === 'number' && max > LONG_TEXT)) {
      return { kind: 'textarea' }
    }
    return { kind: 'text' }
  }
  if (kind === 'datetime') return { kind: 'text' }
  return { kind: 'complex' }
}

/** La couleur de l'objet : la première propriété de format couleur renseignée. */
export function objectColor(schema: Props | null | undefined, values: Props): string | null {
  for (const [name, sub] of Object.entries((schema?.properties ?? {}) as Record<string, Schema>)) {
    const value = values[name]
    if (isColor(sub) && typeof value === 'string' && value) return value
  }
  return null
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

function optionLabel(schema: Schema, option: unknown): string {
  const labels = (schema['x-labels'] ?? {}) as Record<string, string>
  return labels[String(option)] ?? String(option)
}

/** La valeur en lecture. */
function Display({ schema, choice, value }: { schema: Schema; choice: Choice; value: unknown }) {
  const { t } = useTranslation()
  if (isEmpty(value)) return <span className="pg-empty">—</span>
  if (choice.kind === 'switch') {
    return value ? <span>{t('pgYes')}</span> : <span className="pg-muted">{t('pgNo')}</span>
  }
  if (choice.kind === 'segmented' || choice.kind === 'select') return <span>{optionLabel(schema, value)}</span>
  if (choice.kind === 'scale') return <ScaleBars min={choice.min} max={choice.max} value={value} />
  if (choice.kind === 'color') {
    return (
      <span className="pg-color">
        <span className="pg-swatch" style={{ background: String(value) }} aria-hidden="true" />
        <span className="mono">{String(value)}</span>
      </span>
    )
  }
  if (choice.kind === 'chips' && Array.isArray(value)) {
    return (
      <span className="pg-chips">
        {value.map((item, i) => (
          <span key={i} className="pg-chip">
            {optionLabel(choice.items ?? {}, item)}
          </span>
        ))}
      </span>
    )
  }
  return <span className="pg-text">{shown(value)}</span>
}

/** Échelle en lecture : barres pleines jusqu'à la valeur, puis « 4 / 5 ». */
function ScaleBars({ min, max, value }: { min: number; max: number; value: unknown }) {
  const n = typeof value === 'number' ? value : Number(value)
  return (
    <span className="pg-scale-read">
      {Array.from({ length: max - min + 1 }, (_, i) => (
        <span key={i} className={min + i <= n ? 'pg-bar pg-bar-on' : 'pg-bar'} aria-hidden="true" />
      ))}
      <span className="pg-muted small">{`${n} / ${max}`}</span>
    </span>
  )
}

/** Le champ ouvert, d'après le contrôle choisi. */
function Editor({
  name,
  schema,
  choice,
  value,
  required,
  onChange,
}: {
  name: string
  schema: Schema
  choice: Choice
  value: unknown
  required: boolean
  onChange: (next: unknown) => void
}) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState('')
  if (choice.kind === 'segmented') {
    return (
      <div className="pg-segmented" role="radiogroup" aria-label={name}>
        {choice.options.map((option) => {
          const on = same(option, value)
          return (
            <button
              key={String(option)}
              type="button"
              role="radio"
              aria-checked={on}
              className={on ? 'pg-seg pg-seg-on' : 'pg-seg'}
              // Facultative : recliquer la valeur choisie la retire.
              onClick={() => onChange(on && !required ? undefined : option)}
            >
              {optionLabel(schema, option)}
            </button>
          )
        })}
      </div>
    )
  }
  if (choice.kind === 'select') {
    return (
      <select className="pg-input" aria-label={name} value={shown(value)} onChange={(e) => onChange(parseInput('enum', e.target.value))}>
        <option value="">{typeof schema['x-unset'] === 'string' ? schema['x-unset'] : t('refPanelEmptyOption')}</option>
        {choice.options.map((option) => (
          <option key={String(option)} value={String(option)}>
            {optionLabel(schema, option)}
          </option>
        ))}
      </select>
    )
  }
  if (choice.kind === 'scale') {
    const n = typeof value === 'number' ? value : null
    return (
      <div className="pg-scale" role="radiogroup" aria-label={name}>
        {Array.from({ length: choice.max - choice.min + 1 }, (_, i) => {
          const step = choice.min + i
          return (
            <button
              key={step}
              type="button"
              role="radio"
              aria-checked={n === step}
              aria-label={`${step} / ${choice.max}`}
              className={n !== null && step <= n ? 'pg-bar pg-bar-on pg-bar-btn' : 'pg-bar pg-bar-btn'}
              onClick={() => onChange(n === step && !required ? undefined : step)}
            />
          )
        })}
        <span className="pg-muted small">{n === null ? `— / ${choice.max}` : `${n} / ${choice.max}`}</span>
      </div>
    )
  }
  if (choice.kind === 'switch') {
    const on = value === true
    return (
      <button type="button" role="switch" aria-checked={on} aria-label={name} className={on ? 'pg-switch pg-switch-on' : 'pg-switch'} onClick={() => onChange(!on)}>
        <span className="pg-switch-knob" aria-hidden="true" />
      </button>
    )
  }
  if (choice.kind === 'chips') {
    const list = Array.isArray(value) ? value : []
    const inner = kindOf(choice.items)
    const add = (raw: string) => {
      const item = parseInput(inner, raw)
      if (item === undefined) return
      onChange([...list, item])
      setAdding('')
    }
    return (
      <div className="pg-chips pg-chips-edit">
        {list.map((item, i) => (
          <span key={i} className="pg-chip">
            {optionLabel(choice.items ?? {}, item)}
            <IconButton icon="remove" plain label={t('pgChipRemove', { value: String(item) })} onClick={() => onChange(list.filter((_, j) => j !== i))} />
          </span>
        ))}
        {inner === 'enum' ? (
          <select className="pg-input pg-chip-add" aria-label={t('pgChipAdd', { name })} value="" onChange={(e) => add(e.target.value)}>
            <option value="">{t('pgAdd')}</option>
            {((choice.items?.enum as unknown[]) ?? [])
              .filter((o) => !list.some((x) => same(x, o)))
              .map((o) => (
                <option key={String(o)} value={String(o)}>
                  {optionLabel(choice.items ?? {}, o)}
                </option>
              ))}
          </select>
        ) : (
          <>
            <input
              className="pg-input pg-chip-add"
              aria-label={t('pgChipAdd', { name })}
              type={inner === 'integer' || inner === 'number' ? 'number' : 'text'}
              value={adding}
              placeholder={t('pgAdd')}
              onChange={(e) => setAdding(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  e.stopPropagation()
                  add(adding)
                }
              }}
            />
            <button type="button" className="btn btn-sm" disabled={!adding.trim()} onClick={() => add(adding)}>
              {t('pgAdd')}
            </button>
          </>
        )}
      </div>
    )
  }
  if (choice.kind === 'color') {
    const text = shown(value)
    return (
      <div className="pg-color">
        <input type="color" className="pg-color-input" aria-label={t('pgColorPick', { name })} value={/^#[0-9a-f]{6}$/i.test(text) ? text : '#000000'} onChange={(e) => onChange(e.target.value)} />
        <input className="pg-input mono" aria-label={name} value={text} onChange={(e) => onChange(parseInput('string', e.target.value))} />
      </div>
    )
  }
  if (choice.kind === 'textarea') {
    return <textarea className="pg-input pg-textarea" aria-label={name} rows={4} value={shown(value)} onChange={(e) => onChange(parseInput('string', e.target.value))} />
  }
  const kind = kindOf(schema)
  return (
    <input
      className="pg-input"
      aria-label={name}
      type={choice.kind === 'number' ? 'number' : choice.kind === 'date' ? 'date' : 'text'}
      step={choice.kind === 'number' && !choice.integer ? 'any' : undefined}
      value={shown(value)}
      onChange={(e) => onChange(parseInput(kind, e.target.value))}
    />
  )
}

function useErrorText() {
  const { t } = useTranslation()
  return (codes: string[] | undefined) => (codes ?? []).map((code) => t(`refValueError_${code}`, { defaultValue: t('refValueError_other') }))
}

function Row({
  name,
  schema,
  value,
  saved,
  required,
  readOnly,
  codes,
  draft,
  problems,
  onChange,
  onWhole,
}: {
  name: string
  schema: Schema
  value: unknown
  saved: unknown
  required: boolean
  readOnly: boolean
  codes: string[] | undefined
  draft: Props
  problems: FieldProblems
  onChange: (next: unknown) => void
  onWhole: (next: Props) => void
}) {
  const { t } = useTranslation()
  const errorText = useErrorText()
  const choice = choiceOf(schema)
  const [editing, setEditing] = useState(false)
  // La valeur à l'ouverture du champ : Échap la rend.
  const before = useRef<unknown>(value)
  const row = useRef<HTMLDivElement>(null)
  const modified = !same(value, saved)
  const errors = errorText(codes)
  const description = typeof schema.description === 'string' ? schema.description : ''
  const open = () => {
    if (readOnly) return
    before.current = value
    setEditing(true)
  }
  // Le champ prend le focus à l'ouverture : on écrit sans second clic.
  useEffect(() => {
    if (!editing || !row.current) return
    const target = row.current.querySelector<HTMLElement>('.pg-editor input, .pg-editor select, .pg-editor textarea, .pg-editor button')
    target?.focus()
  }, [editing])
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape' && editing) {
      e.stopPropagation()
      onChange(before.current)
      setEditing(false)
      row.current?.querySelector<HTMLElement>('.pg-value')?.focus()
    }
  }
  const label = (
    <span className="pg-name">
      {name}
      {required ? <span className="pg-required"> *</span> : null}
    </span>
  )
  const classes = ['pg-row', modified ? 'pg-row-modified' : '', errors.length ? 'pg-row-error' : '', editing ? 'pg-row-editing' : '']
    .filter(Boolean)
    .join(' ')
  if (choice.kind === 'complex') {
    // Objet ou tableau d'objets : le formulaire des référentiels, toujours ouvert.
    return (
      <div className={`${classes} pg-row-complex`} data-testid={`pg-row-${name}`}>
        {label}
        <div className="pg-complex">
          <SchemaFields
            schema={{ type: 'object', properties: { [name]: schema }, required: required ? [name] : [] }}
            draft={draft}
            readOnly={readOnly}
            problems={problems}
            onChange={(next) => onWhole(next as Props)}
            names={[name]}
            rootLabel={t('cartoProperties')}
          />
        </div>
      </div>
    )
  }
  return (
    <div
      ref={row}
      className={classes}
      data-testid={`pg-row-${name}`}
      onKeyDown={onKeyDown}
      onBlur={(e) => {
        // Quitter la ligne referme le champ en gardant la saisie.
        if (editing && !row.current?.contains(e.relatedTarget as Node | null)) setEditing(false)
      }}
    >
      {label}
      <div className="pg-cell">
        {editing ? (
          <div className="pg-editor">
            <Editor name={name} schema={schema} choice={choice} value={value} required={required} onChange={onChange} />
          </div>
        ) : readOnly ? (
          <div className="pg-value pg-value-readonly">
            <Display schema={schema} choice={choice} value={value} />
          </div>
        ) : (
          <button type="button" className="pg-value" aria-label={t('pgEdit', { name })} onClick={open}>
            <Display schema={schema} choice={choice} value={value} />
          </button>
        )}
        {errors.length > 0 ? <span className="pg-error">{errors.join(' · ')}</span> : null}
        {/* La description sous la valeur, comme sous le champ avant (ticket 6f71bcba). */}
        {description ? <span className="pg-hint">{description}</span> : null}
      </div>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="pg-section" aria-label={title}>
      <h3 className="pg-section-title">{title}</h3>
      <div className="pg-rows">{children}</div>
    </section>
  )
}

export function PropertyGrid({
  schema,
  values,
  saved = {},
  categories,
  opened,
  readOnly,
  problems,
  onChange,
  onOpen,
}: {
  schema: Props
  values: Props
  saved?: Props
  categories?: CartoCategories
  opened: string[]
  readOnly: boolean
  problems: FieldProblems
  onChange: (next: Props) => void
  onOpen: (property: string) => void
}) {
  const { t } = useTranslation()
  const props = (schema.properties ?? {}) as Record<string, Schema>
  const required = requiredOf(schema)
  const { visible, folded } = visibleProperties(schema, values, saved, opened)
  const archimate = visible.filter((p) => Boolean(props[p]?.['x-archimate']))
  const assigned = categories?.properties ?? {}
  const known = new Set((categories?.categories ?? []).map((c) => c.slug))
  const sections: { key: string; title: string; names: string[] }[] = []
  if (archimate.length > 0) sections.push({ key: '~archimate', title: t('pgArchimate'), names: archimate })
  for (const c of categories?.categories ?? []) {
    sections.push({ key: c.slug, title: c.label, names: visible.filter((p) => !archimate.includes(p) && assigned[p] === c.slug) })
  }
  sections.push({
    key: '~none',
    title: t('cartoCategoryNone'),
    names: visible.filter((p) => !archimate.includes(p) && !known.has(assigned[p] ?? '')),
  })
  const row = (name: string) => (
    <Row
      key={name}
      name={name}
      schema={props[name] ?? {}}
      value={values[name]}
      saved={saved[name]}
      required={required.includes(name)}
      readOnly={readOnly}
      codes={problems.get(name)}
      draft={values}
      problems={problems}
      onChange={(next) => {
        const copy = { ...values }
        if (next === undefined) delete copy[name]
        else copy[name] = next
        onChange(copy)
      }}
      onWhole={onChange}
    />
  )
  return (
    <div className="pg">
      {sections
        .filter((s) => s.names.length > 0)
        .map((s) => (
          <Section key={s.key} title={s.title}>
            {s.names.map(row)}
          </Section>
        ))}
      <FoldedZone folded={folded} readOnly={readOnly} onOpen={onOpen} />
    </div>
  )
}
