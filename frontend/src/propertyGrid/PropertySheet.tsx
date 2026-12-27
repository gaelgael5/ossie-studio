import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ComponentProps, FocusEvent, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import {
  and,
  composePaths,
  isControl,
  rankWith,
  schemaMatches,
  uiTypeIs,
} from '@jsonforms/core'
import { createSchemaValidator } from './schemaValidator'
import type {
  ControlProps,
  GroupLayout,
  JsonFormsI18nState,
  JsonFormsRendererRegistryEntry,
  JsonSchema,
  LayoutProps,
  UISchemaElement,
} from '@jsonforms/core'
import { JsonForms, JsonFormsDispatch, withJsonFormsControlProps, withJsonFormsLayoutProps } from '@jsonforms/react'
import { IconButton } from '../components/IconButton'
import { formatNumber, parseNumber } from '../format'
import { isComposing } from '../keyboard'
import { MarkdownDialog } from '../components/MarkdownDialog'
import { FlowContractsEditor } from '../contrats/FlowContractsControl'
import {
  type Control,
  type Schema,
  controlOf,
  enumLabel,
  enumOf,
  enumValue,
  isEmpty,
  itemsOf,
  parseText,
  propertiesOf,
  sameValue,
  scaleOf,
} from './controls'
import { GroupedPicker, groupsOf } from './GroupedPicker'
import { HelpIcon, helpOf } from './HelpIcon'
import { controlLabels, objectUiSchema, withoutProperties } from './uischema'
import type { Visibility } from './conditions'
import { GridValue, type PropertySettings, kindOf } from './valueKinds'
import { RemarkDot } from '../remarks/RemarkDot'

// La fiche d'un objet typé par un schéma (epic « Property grid », ticket 83c2cf15) :
// JSON Forms porte les données, la validation (celle du schéma) et la mise en page ;
// les rendus sont écrits pour Ossie Studio, dans son thème (aucun jeu de rendus prêt à
// l'emploi). Lecture d'abord : chaque ligne montre le nom de la propriété et sa valeur ;
// un clic sur la valeur ouvre le champ sur cette ligne seulement. Une valeur modifiée
// porte un trait de la couleur primaire ; une erreur s'affiche sous le champ.
//
// Trois variantes partagent ces rendus : « inline » (édition en place, lignes de 28 px),
// « inspector » (grille compacte, lignes de 24 px) et « form » (libellé au-dessus du
// champ, aide dessous, valeur dans un cadre : Inspecteur d'un type, ticket cfb09a1b).

const EMPTY = '—'

/** Une erreur de validation telle que JSON Forms la rend (AJV, version de JSON Forms). */
type ErrorObject = Parameters<NonNullable<JsonFormsI18nState['translateError']>>[0]

export type SheetVariant = 'inline' | 'inspector' | 'form'

interface SheetContextValue {
  /** Les données de la fiche et leur remontée immédiate (JSON Forms ne remonte ses
   *  changements qu'après un court délai : un clic sur « Appliquer » doit voir la saisie). */
  data: unknown
  emit: (next: Record<string, unknown>) => void
  saved: unknown
  problems: Map<string, string[]>
  locked: Set<string>
  starred: Set<string>
  marks: Map<string, string>
  readOnly: boolean
  editing: string | null
  setEditing: (path: string | null) => void
  variant: SheetVariant
  /** Sections repliables (Inspecteur) : les titres repliés. */
  foldable: boolean
  folded: Set<string>
  toggleFold: (label: string) => void
  /** Les réglages d'affichage par propriété (fichier d'extension du schéma). */
  settings: Record<string, PropertySettings>
  /** Les champs de base de l'objet hors propriétés (clé, nom…), pour un gabarit de lien. */
  base: Record<string, unknown>
  /** Les conditions d'affichage en erreur : propriété → message (ticket b808461a). */
  conditionErrors: Map<string, string>
  /** Une action au bout de chaque ligne de premier niveau (historique d'une
   *  propriété, ticket 81d9e8be). */
  rowAction?: (name: string, label: string) => ReactNode
  /** Un repère à côté du nom de certaines propriétés de premier niveau (renvoi à une
   *  définition du glossaire, ticket 0a62d480) ; null : rien. */
  nameAddon?: (name: string) => ReactNode
  /** Où les données de la fiche sont rangées dans le fichier de l'objet regardé
   *  (`proprietes` d'un objet de carto, '' : à la racine) : chaque ligne commentée porte
   *  la pastille de ses remarques ouvertes (epic « Remarques », ticket 2) ; null : rien. */
  remarkPrefix: string | null
}

const SheetContext = createContext<SheetContextValue>({
  data: undefined,
  emit: () => undefined,
  saved: undefined,
  problems: new Map(),
  locked: new Set(),
  starred: new Set(),
  marks: new Map(),
  readOnly: true,
  editing: null,
  setEditing: () => undefined,
  variant: 'inline',
  foldable: false,
  folded: new Set(),
  toggleFold: () => undefined,
  settings: {},
  base: {},
  conditionErrors: new Map(),
  remarkPrefix: null,
})

/** Un chemin de champ du serveur (« paliers[2] › reduction ») en chemin JSON Forms (« paliers.2.reduction »). */
export function sheetPath(field: string): string {
  return field
    .split(' › ')
    .flatMap((part) => {
      const out: string[] = []
      const name = part.replace(/\[(\d+)\]/g, (_m, n: string) => {
        out.push(n)
        return ''
      })
      return name ? [name, ...out] : out
    })
    .join('.')
}

/** Une copie de `data` où le champ `path` (chemin JSON Forms) vaut `value` ; `undefined`
 *  retire la propriété. */
function setIn(data: unknown, parts: string[], value: unknown): unknown {
  if (parts.length === 0) return value
  const [head, ...rest] = parts
  if (Array.isArray(data)) {
    const list = [...data]
    list[Number(head)] = setIn(list[Number(head)], rest, value)
    return list
  }
  const object: Record<string, unknown> = data && typeof data === 'object' ? { ...(data as Record<string, unknown>) } : {}
  const child = setIn(object[head], rest, value)
  if (child === undefined) delete object[head]
  else object[head] = child
  return object
}

/** Le changement d'un champ : JSON Forms le garde, la fiche le remonte aussitôt. */
function useChange(handleChange: (path: string, value: unknown) => void) {
  const ctx = useContext(SheetContext)
  return (path: string, value: unknown) => {
    handleChange(path, value)
    ctx.emit(setIn(ctx.data, path ? path.split('.') : [], value) as Record<string, unknown>)
  }
}

function valueAt(data: unknown, path: string): unknown {
  let current = data
  for (const part of path ? path.split('.') : []) {
    if (current === null || typeof current !== 'object') return undefined
    current = (current as Record<string, unknown>)[part]
  }
  return current
}

/** Les chemins JSON Forms des champs en erreur (une propriété requise manquante est
 *  attribuée à la propriété elle-même, comme JSON Forms l'affiche). */
export function errorPaths(errors: ErrorObject[]): Set<string> {
  const out = new Set<string>()
  for (const e of errors) {
    const base = e.instancePath.split('/').filter(Boolean).join('.')
    const missing = e.keyword === 'required' ? String((e.params as { missingProperty?: string }).missingProperty ?? '') : ''
    out.add(missing ? (base ? `${base}.${missing}` : missing) : base)
  }
  return out
}

// Les messages que le serveur emploie déjà pour les mêmes refus (`refValueError_*`) :
// une erreur vue par la fiche et par le serveur ne s'affiche qu'une fois.
function errorText(t: TFunction, error: ErrorObject): string {
  const params = error.params as Record<string, unknown>
  const limit = params.limit
  switch (error.keyword) {
    case 'required':
      return t('refValueError_value_required')
    case 'minimum':
    case 'exclusiveMinimum':
      return t('pgError_minimum', { limit })
    case 'maximum':
    case 'exclusiveMaximum':
      return t('pgError_maximum', { limit })
    case 'minLength':
      return t('pgError_minLength', { limit })
    case 'maxLength':
      return t('pgError_maxLength', { limit })
    case 'enum':
      return t('refValueError_value_enum')
    case 'type':
      return t('refValueError_value_type')
    case 'format':
      return t('refValueError_value_format')
    case 'pattern':
      return t('pgError_pattern')
    default:
      return t('refValueError_other')
  }
}

/** La propriété de premier niveau qu'une erreur vise ('' : l'objet lui-même). */
function topProperty(error: ErrorObject): string {
  const [first] = error.instancePath
    .split('/')
    .slice(1)
    .map((part) => part.replace(/~1/g, '/').replace(/~0/g, '~'))
  if (first !== undefined) return first
  return error.keyword === 'required' ? String((error.params as { missingProperty?: string }).missingProperty ?? '') : ''
}

/** Les erreurs des propriétés que la fiche ne rend pas (masquées dans les grilles,
 *  cachées par leur condition, repliées car vides) : une par propriété, avec son nom et
 *  son libellé quand il diffère (ticket D11). Elles restent validées, puisque le serveur
 *  peut les refuser ; la fiche les nomme au lieu de bloquer l'enregistrement en silence. */
export function unshownErrors(
  errors: ErrorObject[],
  shown: Map<string, string>,
  labels: Map<string, string>,
  text: (error: ErrorObject) => string,
): { name: string; label: string; message: string }[] {
  const out = new Map<string, { name: string; label: string; message: string }>()
  for (const error of errors) {
    const name = topProperty(error)
    if (shown.has(name) || out.has(name)) continue
    out.set(name, { name, label: labels.get(name) ?? name, message: text(error) })
  }
  return [...out.values()]
}

/** Le schéma tel que la fiche le valide : `additionalProperties` retiré (une propriété
 *  montrée ailleurs, liée à un référentiel par exemple, ne doit pas compter en erreur ;
 *  le serveur garde la règle). */
function relaxed(schema: Schema): Schema {
  const rest = { ...schema }
  delete rest.additionalProperties
  return rest
}

/** Le validateur tel que JSON Forms le reçoit. */
type FormsAjv = NonNullable<ComponentProps<typeof JsonForms>['ajv']>

/** Le validateur de la fiche : sans code évalué, la politique de contenu de l'écran
 *  l'interdit (voir schemaValidator.ts). JSON Forms n'en appelle que `compile` et
 *  `validate`. */
function sheetAjv(): FormsAjv {
  const ajv = createSchemaValidator()
  // Formats propres aux schémas d'Ossie Studio : acceptés tels quels.
  for (const name of ['color', 'hex-color', 'textarea', 'markdown', 'multiline', 'svg-path']) ajv.addFormat(name, true)
  return ajv as unknown as FormsAjv
}

/** La valeur en lecture : tiret atténué si vide (en formulaire : « Non renseigné », ou
 *  « Non » pour un interrupteur) ; sinon le rendu « grille » de son genre, pris dans le
 *  registre des rendus (ticket 5b64404c). */
function ValueView({ schema, value, control, settings }: { schema: Schema; value: unknown; control: Control; settings?: PropertySettings }) {
  const { t } = useTranslation()
  const ctx = useContext(SheetContext)
  const form = ctx.variant === 'form'
  // L'objet entier (ses champs de base puis ses propriétés), pour un gabarit de lien.
  const record = { ...ctx.base, ...((ctx.data as Record<string, unknown> | undefined) ?? {}) }
  if (isEmpty(value) && !kindOf(schema, settings).showsEmpty) {
    if (!form) return <span className="pg-empty">{EMPTY}</span>
    return <span className="pg-empty">{control === 'switch' ? t('pgNo') : t('pgFormEmpty')}</span>
  }
  return <GridValue schema={schema} value={value} settings={settings} record={record} />
}

/** Le texte de l'unité réglée d'une propriété (ticket 8c442f92). */
function unitText(settings: PropertySettings | undefined): string | undefined {
  const unit = settings?.unite
  const text = unit && typeof unit === 'object' ? (unit as Record<string, unknown>).texte : undefined
  return typeof text === 'string' && text.trim() ? text.trim() : undefined
}

/** Les contrôles qui valident leur choix d'un geste (la ligne se referme aussitôt). */
const DISCRETE = new Set<Control>(['segmented', 'select', 'switch', 'scale'])

function Editor({
  control,
  schema,
  value,
  label,
  required,
  onChange,
  onDone,
  unit,
}: {
  control: Control
  schema: Schema
  value: unknown
  label: string
  required: boolean
  onChange: (next: unknown) => void
  onDone: () => void
  /** L'unité réglée d'un nombre, montrée à côté du champ (ticket 8c442f92). */
  unit?: string
}) {
  const { t, i18n } = useTranslation()
  const choose = (next: unknown) => {
    onChange(next)
    onDone()
  }
  if (control === 'segmented') {
    const options = enumOf(schema) ?? []
    const unset = typeof schema['x-unset'] === 'string' ? (schema['x-unset'] as string) : EMPTY
    return (
      <div role="radiogroup" aria-label={label} className="pg-segmented">
        {!required ? (
          <button type="button" role="radio" aria-checked={isEmpty(value)} className={`pg-seg${isEmpty(value) ? ' active' : ''}`} onClick={() => choose(undefined)}>
            {unset}
          </button>
        ) : null}
        {options.map((option, i) => (
          <button
            key={String(option)}
            type="button"
            role="radio"
            aria-checked={value === option}
            autoFocus={value === option || (i === 0 && isEmpty(value))}
            className={`pg-seg${value === option ? ' active' : ''}`}
            onClick={() => choose(option)}
          >
            {enumLabel(schema, option)}
          </button>
        ))}
      </div>
    )
  }
  if (control === 'select') {
    const unset = typeof schema['x-unset'] === 'string' ? (schema['x-unset'] as string) : t('refPanelEmptyOption')
    // Choix rangés par groupe (`x-groups`) : filtre et arborescence au lieu d'une liste.
    if (groupsOf(schema)) {
      return <GroupedPicker schema={schema} value={value} label={label} required={required} unset={unset} onChoose={choose} />
    }
    return (
      <select autoFocus aria-label={label} className="select pg-input" value={isEmpty(value) ? '' : String(value)} onChange={(e) => choose(enumValue(schema, e.target.value))}>
        <option value="">{unset}</option>
        {(enumOf(schema) ?? []).map((option) => (
          <option key={String(option)} value={String(option)}>
            {enumLabel(schema, option)}
          </option>
        ))}
      </select>
    )
  }
  if (control === 'switch') {
    const on = value === true
    return (
      <button type="button" role="switch" autoFocus aria-checked={on} aria-label={label} className={`pg-switch${on ? ' on' : ''}`} onClick={() => choose(!on)}>
        <span className="pg-switch-knob" />
      </button>
    )
  }
  if (control === 'scale') {
    const range = scaleOf(schema) ?? { min: 0, max: 0 }
    const n = typeof value === 'number' ? value : null
    return (
      <div role="radiogroup" aria-label={label} className="pg-scale-edit">
        {Array.from({ length: range.max - range.min + 1 }, (_, i) => range.min + i).map((step) => (
          <button
            key={step}
            type="button"
            role="radio"
            aria-checked={n === step}
            aria-label={String(step)}
            autoFocus={n === step || (n === null && step === range.min)}
            className={`pg-scale-step pg-scale-button${n !== null && step <= n ? ' filled' : ''}`}
            onClick={() => choose(step)}
          />
        ))}
        <span className="pg-scale-label">{n === null ? EMPTY : `${n} / ${range.max}`}</span>
        {!required && n !== null ? <IconButton icon="remove" label={t('pgClear', { name: label })} onClick={() => choose(undefined)} /> : null}
      </div>
    )
  }
  if (control === 'chips') {
    return <ChipsEditor schema={schema} value={value} label={label} onChange={onChange} />
  }
  if (control === 'color') {
    const text = isEmpty(value) ? '' : String(value)
    return (
      <span className="pg-color-edit">
        <input type="color" aria-label={t('pgColorPick', { name: label })} value={/^#[0-9a-f]{6}$/i.test(text) ? text : '#000000'} onChange={(e) => onChange(e.target.value)} />
        <input autoFocus aria-label={label} className="input pg-input mono" value={text} onChange={(e) => onChange(parseText(schema, e.target.value))} />
      </span>
    )
  }
  if (control === 'textarea') {
    return (
      <textarea autoFocus aria-label={label} className="textarea pg-input" rows={3} value={isEmpty(value) ? '' : String(value)} onChange={(e) => onChange(parseText(schema, e.target.value))} />
    )
  }
  // Un nombre se saisit dans la culture de l'utilisateur (ticket 27392178).
  if (control === 'number') return <NumberInput schema={schema} value={value} label={label} unit={unit} onChange={onChange} />
  const type = control === 'date' ? 'date' : 'text'
  return (
    <input
      autoFocus
      aria-label={label}
      className="input pg-input"
      type={type}
      lang={control === 'date' ? i18n.language : undefined}
      step={schema.type === 'number' ? 'any' : undefined}
      placeholder={control === 'datetime' ? '2026-11-24T10:00:00Z' : undefined}
      value={isEmpty(value) ? '' : String(value)}
      onChange={(e) => onChange(parseText(schema, e.target.value))}
    />
  )
}

/** La saisie d'un nombre dans la culture (« 1 250,75 » en fr-FR) ; la valeur
 *  enregistrée reste un nombre JSON. Une saisie illisible est remontée telle quelle : la
 *  validation du schéma la signale sous le champ. */
function NumberInput({
  schema,
  value,
  label,
  unit,
  onChange,
}: {
  schema: Schema
  value: unknown
  label: string
  /** L'unité réglée, affichée à côté du champ, non saisie (ticket 8c442f92). */
  unit?: string
  onChange: (next: unknown) => void
}) {
  const { i18n } = useTranslation()
  const [text, setText] = useState(() => (typeof value === 'number' ? formatNumber(value, i18n.language) : isEmpty(value) ? '' : String(value)))
  const input = (
    <input
      autoFocus
      aria-label={label}
      className="input pg-input"
      type="text"
      inputMode="decimal"
      value={text}
      onChange={(e) => {
        setText(e.target.value)
        if (e.target.value.trim() === '') return onChange(undefined)
        const parsed = parseNumber(e.target.value, i18n.language)
        onChange(parsed === null || (schema.type === 'integer' && !Number.isInteger(parsed)) ? e.target.value : parsed)
      }}
    />
  )
  return unit ? (
    <span className="pg-unit-field">
      {input}
      <span className="pg-unit">{unit}</span>
    </span>
  ) : (
    input
  )
}

function ChipsEditor({ schema, value, label, onChange }: { schema: Schema; value: unknown; label: string; onChange: (next: unknown) => void }) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState('')
  const list = Array.isArray(value) ? value : []
  const items = itemsOf(schema)
  const options = enumOf(items)
  const set = (next: unknown[]) => onChange(next.length > 0 ? next : undefined)
  const add = (raw: string) => {
    const item = options ? enumValue(items, raw) : parseText(items, raw.trim())
    if (item === undefined) return
    set([...list, item])
    setDraft('')
  }
  return (
    <span className="pg-chips pg-chips-edit">
      {list.map((item, i) => (
        <span key={i} className="pg-tag pg-chip">
          {options ? enumLabel(items, item) : String(item)}
          <IconButton icon="remove" plain label={t('pgChipRemove', { value: String(item) })} onClick={() => set(list.filter((_, j) => j !== i))} />
        </span>
      ))}
      {options ? (
        <select autoFocus aria-label={t('pgChipAdd', { name: label })} className="select pg-input pg-chip-input" value="" onChange={(e) => add(e.target.value)}>
          <option value="">{t('pgChipAddOption')}</option>
          {options.filter((o) => !list.includes(o)).map((o) => (
            <option key={String(o)} value={String(o)}>
              {enumLabel(items, o)}
            </option>
          ))}
        </select>
      ) : (
        <input
          autoFocus
          aria-label={t('pgChipAdd', { name: label })}
          className="input pg-input pg-chip-input"
          placeholder={t('pgChipAddOption')}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Composition en cours : Entrée valide les caractères, pas la pastille (61153ea5).
            if (isComposing(e)) return
            if (e.key === 'Enter' && draft.trim()) {
              e.preventDefault()
              e.stopPropagation()
              add(draft)
            }
          }}
        />
      )}
    </span>
  )
}

/** La description d'une propriété : `description`, sinon son titre s'il dit autre chose que son nom. */
function hintOf(schema: Schema | undefined, name: string): string {
  const description = typeof schema?.description === 'string' ? schema.description : ''
  const title = typeof schema?.title === 'string' ? schema.title : ''
  return description || (title && title !== name ? title : '')
}

/** Le signe d'une condition d'affichage en erreur (U+26A0). */
const WARNING = '\u26a0'

/** Une condition d'affichage qui échoue : la propriété reste affichée, le message du
 *  moteur en infobulle et dans le nom accessible. */
function ConditionWarning({ message }: { message: string }) {
  const { t } = useTranslation()
  const text = t('pgConditionFailed', { message })
  return (
    <span className="pg-condition-warning" role="img" aria-label={text} title={text}>
      {WARNING}
    </span>
  )
}

/** Une ligne de la fiche : nom de la propriété, valeur, trait si modifiée, erreur dessous. */
function Row({
  path,
  label,
  required,
  modified,
  messages,
  mark,
  hint,
  help,
  remarkSubtree = false,
  children,
}: {
  path: string
  label: string
  required: boolean
  modified: boolean
  messages: string[]
  mark?: string
  /** La description de la propriété : au survol du nom, et sous le champ ouvert. */
  hint?: string
  /** L'aide de la propriété (`description`, ticket 77e13556) : une icône ⓘ à côté du nom. */
  help?: string
  /** Ligne repliée d'un objet ou d'une liste : sa pastille compte aussi les remarques
   *  sur ce qu'elle cache. */
  remarkSubtree?: boolean
  children: ReactNode
}) {
  // En formulaire, l'aide se lit sous le libellé plutôt qu'au survol.
  const sheet = useContext(SheetContext)
  const form = sheet.variant === 'form'
  // Une condition d'affichage en erreur : la propriété reste affichée, marquée (ticket
  // b808461a).
  const conditionError = sheet.conditionErrors.get(path)
  // L'action de la ligne (historique…) : propriétés de premier niveau seulement.
  const action = sheet.rowAction && !path.includes('.') ? sheet.rowAction(path, label) : null
  // Le repère après le nom (renvoi au glossaire) : premier niveau seulement.
  const addon = sheet.nameAddon && !path.includes('.') ? sheet.nameAddon(path) : null
  // En formulaire, l'aide est déjà en clair : pas d'icône.
  const showHelp = !form && Boolean(help)
  // La pastille des remarques sur cette propriété (rien sans remarque ouverte).
  const remarkPath = sheet.remarkPrefix === null ? null : sheet.remarkPrefix ? `${sheet.remarkPrefix}.${path}` : path
  const dot = remarkPath ? <RemarkDot path={remarkPath} label={label} subtree={remarkSubtree} /> : null
  return (
    <div className={`pg-row${modified ? ' modified' : ''}${messages.length > 0 ? ' invalid' : ''}`} data-testid={`pg-row-${path}`}>
      {(showHelp && help) || conditionError || addon || dot ? (
        // Le nom se coupe en points de suspension, les icônes restent visibles.
        <span className="pg-name has-help">
          <span className="pg-name-text" title={label}>
            {label}
            {required ? <span className="pg-required">{' *'}</span> : null}
            {mark ? <span className="pg-mark">{mark}</span> : null}
          </span>
          {conditionError ? <ConditionWarning message={conditionError} /> : null}
          {showHelp && help ? <HelpIcon name={label} text={help} /> : null}
          {addon}
          {dot}
        </span>
      ) : (
        <span className="pg-name" title={hint || label}>
          {label}
          {required ? <span className="pg-required">{' *'}</span> : null}
          {mark ? <span className="pg-mark">{mark}</span> : null}
        </span>
      )}
      {form && hint ? <span className="pg-help">{hint}</span> : null}
      <div className="pg-cell">
        {children}
        {messages.length > 0 ? <span className="pg-error">{messages.join(' · ')}</span> : null}
      </div>
      {sheet.rowAction ? <span className="pg-row-action">{action}</span> : null}
    </div>
  )
}

function useRowState(path: string, data: unknown, enabled: boolean, errors: string) {
  const ctx = useContext(SheetContext)
  const modified = !sameValue(data, valueAt(ctx.saved, path))
  const extra = ctx.problems.get(path) ?? []
  const messages = [...(errors ? errors.split('\n').filter(Boolean) : []), ...extra]
  const editable = enabled && !ctx.readOnly && !ctx.locked.has(path)
  return {
    ctx,
    modified,
    messages: [...new Set(messages)],
    editable,
    mark: ctx.marks.get(path),
    starred: ctx.starred.has(path),
  }
}

function SheetControl(props: ControlProps) {
  const { data, path, schema, label, required, errors, enabled, visible, handleChange } = props
  const { t } = useTranslation()
  const { ctx, modified, messages, editable, mark, starred } = useRowState(path, data, enabled, errors)
  const change = useChange(handleChange)
  const control = controlOf(schema as Schema)
  // Le genre de la valeur (registre des rendus) : son rendu, et son champ s'il en a un.
  const settings = ctx.settings[path]
  const valueKind = kindOf(schema as Schema, settings)
  const KindEdit = valueKind.Edit
  const open = editable && ctx.editing === path
  const initial = useRef<unknown>(undefined)
  const valueButton = useRef<HTMLButtonElement>(null)
  const wasOpen = useRef(false)
  // Ticket ae88ff34 : un champ multiligne se lit et se rédige dans une fenêtre, en Markdown.
  const [long, setLong] = useState(false)
  useEffect(() => {
    // Ligne refermée : le focus revient sur sa valeur (Tab reprend de là).
    if (wasOpen.current && !open) valueButton.current?.focus()
    wasOpen.current = open
  }, [open])
  if (!visible) return null
  const name = label || path
  const hint = hintOf(schema as Schema, name)
  const set = (next: unknown) => change(path, next)
  const close = () => ctx.setEditing(null)
  const onKeyDown = (e: KeyboardEvent) => {
    // Composition en cours (61153ea5) : ni Entrée ni Échap ne referment la ligne, la
    // méthode de saisie s'en sert pour valider ou abandonner la proposition.
    if (isComposing(e)) return
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      set(initial.current)
      close()
    } else if (e.key === 'Enter' && control !== 'textarea' && !(e.target instanceof HTMLButtonElement)) {
      e.preventDefault()
      close()
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && control === 'textarea') {
      // Zone de lignes : Entrée va à la ligne, Ctrl/⌘+Entrée valide la saisie.
      e.preventDefault()
      close()
    }
  }
  const onBlur = (e: FocusEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) close()
  }
  // `x-plain-lines` : lignes de texte brut saisies sur place (pas la fenêtre Markdown, dont
  // l'éditeur réécrirait le texte : échappements, paragraphes).
  if (control === 'textarea' && (schema as Schema)['x-plain-lines'] !== true) {
    const text = isEmpty(data) ? '' : String(data)
    return (
      <Row path={path} label={name} required={Boolean(required) || starred} modified={modified} messages={messages} mark={mark} hint={hint} help={helpOf(schema as Schema)}>
        {editable || text ? (
          <button
            ref={valueButton}
            type="button"
            className="pg-value"
            aria-label={t(editable ? 'pgEditValue' : 'pgReadValue', { name })}
            onClick={() => setLong(true)}
          >
            <ValueView schema={schema as Schema} value={data} control={control} settings={settings} />
          </button>
        ) : (
          <span className="pg-value pg-value-static">
            <ValueView schema={schema as Schema} value={data} control={control} settings={settings} />
          </span>
        )}
        {long ? (
          <MarkdownDialog
            title={name}
            initial={text}
            readOnly={!editable}
            onApply={(next) => {
              set(next.trim() === '' ? undefined : next.replace(/\n+$/, ''))
              setLong(false)
            }}
            onClose={() => setLong(false)}
          />
        ) : null}
      </Row>
    )
  }
  return (
    <Row path={path} label={name} required={Boolean(required) || starred} modified={modified} messages={messages} mark={mark} hint={hint} help={helpOf(schema as Schema)}>
      {open ? (
        <div className="pg-edit" onKeyDown={onKeyDown} onBlur={onBlur}>
          {KindEdit ? (
            <KindEdit schema={schema as Schema} value={data} settings={settings} label={name} required={Boolean(required)} onChange={set} onDone={close} />
          ) : (
            <Editor
              control={control}
              schema={schema as Schema}
              value={data}
              label={name}
              required={Boolean(required)}
              onChange={set}
              onDone={DISCRETE.has(control) ? close : () => undefined}
              unit={unitText(settings)}
            />
          )}
          {hint ? <span className="field-hint pg-hint">{hint}</span> : null}
        </div>
      ) : editable && valueKind.interactive && !isEmpty(data) ? (
        // Un rendu qui contient un lien (ticket 06e46d8b) : le lien reste cliquable, un
        // bouton à côté ouvre l'édition.
        <span className="pg-value-row">
          <span className="pg-value pg-value-static">
            <ValueView schema={schema as Schema} value={data} control={control} settings={settings} />
          </span>
          <IconButton
            icon="edit"
            label={t('pgEditValue', { name })}
            onClick={() => {
              initial.current = data
              ctx.setEditing(path)
            }}
          />
        </span>
      ) : editable ? (
        <button
          ref={valueButton}
          type="button"
          className="pg-value"
          aria-label={t('pgEditValue', { name })}
          onClick={() => {
            initial.current = data
            ctx.setEditing(path)
          }}
        >
          <ValueView schema={schema as Schema} value={data} control={control} settings={settings} />
        </button>
      ) : (
        <span className="pg-value pg-value-static">
          <ValueView schema={schema as Schema} value={data} control={control} settings={settings} />
        </span>
      )}
    </Row>
  )
}

/** Un objet imbriqué : replié avec son nombre de propriétés ; déplié, ses propriétés
 *  en retrait, avec les mêmes règles. */
function SheetObject(props: ControlProps) {
  const { data, path, schema, label, required, errors, enabled, visible, renderers, cells } = props
  const { t } = useTranslation()
  const { modified, messages, mark, starred } = useRowState(path, data, enabled, errors)
  const [unfolded, setUnfolded] = useState(false)
  if (!visible) return null
  const name = label || path
  const count = propertiesOf(schema as Schema).filter(([key]) => !isEmpty((data as Record<string, unknown> | undefined)?.[key])).length
  return (
    <>
      <Row path={path} label={name} required={Boolean(required) || starred} modified={modified} messages={messages} mark={mark} hint={hintOf(schema as Schema, name)} help={helpOf(schema as Schema)} remarkSubtree={!unfolded}>
        <button type="button" className="pg-value pg-fold" aria-expanded={unfolded} onClick={() => setUnfolded(!unfolded)}>
          <span className="pg-fold-mark" aria-hidden="true">
            {unfolded ? '▾' : '▸'}
          </span>
          {t('pgObjectCount', { count })}
        </button>
      </Row>
      {unfolded ? (
        <div className="pg-nested">
          <JsonFormsDispatch
            schema={schema}
            uischema={objectUiSchema(schema as Schema)}
            path={path}
            enabled={enabled}
            renderers={renderers}
            cells={cells}
          />
        </div>
      ) : null}
    </>
  )
}

/** Un tableau d'objets : replié avec son nombre d'éléments ; déplié, chaque élément en
 *  retrait (ajout, retrait, déplacement quand la fiche s'édite). */
function SheetObjectList(props: ControlProps) {
  const { data, path, schema, label, required, errors, enabled, visible, renderers, cells, handleChange } = props
  const { t } = useTranslation()
  const { modified, messages, editable, mark, starred } = useRowState(path, data, enabled, errors)
  const change = useChange(handleChange)
  const [unfolded, setUnfolded] = useState(false)
  if (!visible) return null
  const name = label || path
  const list = Array.isArray(data) ? (data as unknown[]) : []
  const items = itemsOf(schema as Schema)
  const set = (next: unknown[]) => change(path, next.length > 0 ? next : undefined)
  const move = (from: number, to: number) => {
    const next = [...list]
    const [item] = next.splice(from, 1)
    next.splice(to, 0, item)
    set(next)
  }
  return (
    <>
      <Row path={path} label={name} required={Boolean(required) || starred} modified={modified} messages={messages} mark={mark} hint={hintOf(schema as Schema, name)} help={helpOf(schema as Schema)} remarkSubtree={!unfolded}>
        <button type="button" className="pg-value pg-fold" aria-expanded={unfolded} onClick={() => setUnfolded(!unfolded)}>
          <span className="pg-fold-mark" aria-hidden="true">
            {unfolded ? '▾' : '▸'}
          </span>
          {t('pgItemCount', { count: list.length })}
        </button>
      </Row>
      {unfolded ? (
        <div className="pg-nested">
          {list.map((_item, index) => (
            <div key={index} className="pg-item">
              <div className="pg-item-head">
                <span className="pg-item-index">{`#${index + 1}`}</span>
                {editable ? (
                  <span className="pg-item-actions">
                    <IconButton icon="up" plain label={t('refPanelItemUp', { index })} disabled={index === 0} onClick={() => move(index, index - 1)} />
                    <IconButton icon="down" plain label={t('refPanelItemDown', { index })} disabled={index === list.length - 1} onClick={() => move(index, index + 1)} />
                    <IconButton icon="remove" plain label={t('refPanelItemRemove', { index })} onClick={() => set(list.filter((_, i) => i !== index))} />
                  </span>
                ) : null}
              </div>
              <JsonFormsDispatch
                schema={items as JsonSchema}
                uischema={objectUiSchema(items)}
                path={composePaths(path, String(index))}
                enabled={enabled}
                renderers={renderers}
                cells={cells}
              />
            </div>
          ))}
          {editable ? (
            <button type="button" className="btn btn-sm pg-add" onClick={() => set([...list, {}])}>
              {t('refPanelAddItem')}
            </button>
          ) : null}
        </div>
      ) : null}
    </>
  )
}

function SheetVertical({ uischema, schema, path, enabled, visible, renderers, cells }: LayoutProps) {
  if (!visible) return null
  const elements = (uischema as unknown as { elements: UISchemaElement[] }).elements ?? []
  return (
    <>
      {elements.map((element, i) => (
        <JsonFormsDispatch key={i} uischema={element} schema={schema} path={path} enabled={enabled} renderers={renderers} cells={cells} />
      ))}
    </>
  )
}

function SheetGroup({ uischema, schema, path, enabled, visible, renderers, cells }: LayoutProps) {
  const ctx = useContext(SheetContext)
  if (!visible) return null
  const group = uischema as GroupLayout
  const label = group.label ?? ''
  const folded = ctx.foldable && ctx.folded.has(label)
  return (
    <section className="pg-section" aria-label={label}>
      <h4 className="pg-section-title">
        {ctx.foldable ? (
          // Repliable (Inspecteur) : le titre est un bouton, avec le nombre de réglages.
          <button type="button" className="pg-section-toggle" aria-expanded={!folded} onClick={() => ctx.toggleFold(label)}>
            <span className="pg-fold-mark" aria-hidden="true">
              {folded ? '▸' : '▾'}
            </span>
            {label}
            <span className="pg-section-count">{group.elements.length}</span>
          </button>
        ) : (
          label
        )}
      </h4>
      {folded
        ? null
        : group.elements.map((element, i) => (
            <JsonFormsDispatch key={i} uischema={element} schema={schema} path={path} enabled={enabled} renderers={renderers} cells={cells} />
          ))}
    </section>
  )
}

/** Un testeur par règle de choix de contrôle (`controlOf`) : le registre dit, règle par
 *  règle, quel rendu sert ; les contrôles simples partagent la ligne de fiche. */
const controlIs = (control: Control) => and(isControl, schemaMatches((s) => controlOf(s as Schema) === control))
const SIMPLE_CONTROLS: Control[] = ['segmented', 'select', 'scale', 'number', 'switch', 'chips', 'date', 'datetime', 'color', 'textarea', 'text']
const sheetControl = withJsonFormsControlProps(SheetControl)

/** Relation Flux → contrats (ticket 38b57b11) : la propriété de base `contrats` d'un
 *  Flux se saisit en choisissant un contrat, puis une opération parmi les siennes. */
function SheetFlowContracts(props: ControlProps) {
  const { data, path, schema, label, required, errors, enabled, visible, handleChange } = props
  const { modified, messages, editable, mark, starred } = useRowState(path, data, enabled, errors)
  const change = useChange(handleChange)
  if (!visible) return null
  const name = label || path
  return (
    <Row path={path} label={name} required={Boolean(required) || starred} modified={modified} messages={messages} mark={mark} hint={hintOf(schema as Schema, name)} help={helpOf(schema as Schema)}>
      <FlowContractsEditor value={data} editable={editable} onChange={(next) => change(path, next)} />
    </Row>
  )
}

const isFlowContracts = and(isControl, schemaMatches((s) => Boolean((s as Record<string, unknown>)['x-flow-contracts'])))

export const SHEET_RENDERERS: JsonFormsRendererRegistryEntry[] = [
  { tester: rankWith(5, isFlowContracts), renderer: withJsonFormsControlProps(SheetFlowContracts) },
  { tester: rankWith(1, uiTypeIs('VerticalLayout')), renderer: withJsonFormsLayoutProps(SheetVertical) },
  { tester: rankWith(1, uiTypeIs('Group')), renderer: withJsonFormsLayoutProps(SheetGroup) },
  // Repli : un schéma sans type connu s'affiche en lecture, comme un texte.
  { tester: rankWith(1, isControl), renderer: sheetControl },
  ...SIMPLE_CONTROLS.map((control) => ({ tester: rankWith(3, controlIs(control)), renderer: sheetControl })),
  { tester: rankWith(3, controlIs('object')), renderer: withJsonFormsControlProps(SheetObject) },
  { tester: rankWith(3, controlIs('objectList')), renderer: withJsonFormsControlProps(SheetObjectList) },
]

export interface PropertySheetProps {
  schema: Schema
  uischema: UISchemaElement
  data: Record<string, unknown>
  /** Les valeurs enregistrées : une ligne qui en diffère porte le trait « modifiée ». */
  saved: Record<string, unknown>
  readOnly: boolean
  /** Problèmes venus d'ailleurs (serveur, règles de l'écran), par chemin de champ du
   *  serveur (« paliers[2] › reduction »), messages déjà rédigés. */
  problems?: Map<string, string[]>
  /** Propriétés en lecture seule (chemins de champ du serveur) : clé d'une valeur, propriété mappée. */
  locked?: string[]
  /** Propriétés marquées d'un astérisque atténué sans être requises : la clé d'une valeur. */
  starred?: string[]
  /** Un repère discret après le nom de certaines propriétés (« mappée »). */
  marks?: Map<string, string>
  variant?: SheetVariant
  /** Sections repliables, titre suivi du nombre de réglages (Inspecteur, ticket 053d7451). */
  foldable?: boolean
  label: string
  onChange: (next: Record<string, unknown>) => void
  /** Les champs en erreur selon le schéma (chemins JSON Forms). */
  onErrors?: (paths: Set<string>) => void
  /** Les réglages d'affichage par propriété (section `proprietes` du fichier
   *  d'extension du schéma, ticket 675c2a5a) : le contrôle réglé choisit le rendu. */
  settings?: Record<string, PropertySettings>
  /** Les champs de base de l'objet hors propriétés (`cle`, `nom`, `documentation` d'un
   *  objet de carto), qu'un gabarit de lien peut employer (ticket 04b3b489). */
  base?: Record<string, unknown>
  /** Ce que les conditions d'affichage cachent, ou signalent en erreur (ticket
   *  b808461a, `useConditions`) ; absent : tout est affiché. */
  visibility?: Visibility
  /** Une action au bout de chaque ligne de premier niveau, visible au survol et au
   *  focus de la ligne (historique d'une propriété, ticket 81d9e8be). */
  rowAction?: (name: string, label: string) => ReactNode
  /** Un repère à côté du nom des propriétés de premier niveau (renvoi à une définition
   *  du glossaire, ticket 0a62d480). */
  nameAddon?: (name: string) => ReactNode
  /** Où les données de la fiche sont rangées dans le fichier de l'objet regardé par les
   *  remarques (`proprietes` d'un objet de carto ; '' : à la racine). Donné, chaque
   *  propriété visée par une remarque ouverte porte sa pastille (epic « Remarques »,
   *  ticket 2) ; absent : aucune pastille. */
  remarkPath?: string
}

export function PropertySheet({
  schema,
  uischema,
  data,
  saved,
  readOnly,
  problems,
  locked,
  starred,
  marks,
  variant = 'inline',
  foldable = false,
  label,
  onChange,
  onErrors,
  settings,
  base,
  visibility,
  rowAction,
  nameAddon,
  remarkPath,
}: PropertySheetProps) {
  const { t, i18n } = useTranslation()
  const [editing, setEditing] = useState<string | null>(null)
  const [folded, setFolded] = useState<Set<string>>(() => new Set())
  const ajv = useMemo(sheetAjv, [])
  const sheetSchema = useMemo(() => relaxed(schema) as JsonSchema, [schema])
  const translations = useMemo(
    () => ({ locale: i18n.language, translateError: (error: ErrorObject) => errorText(t, error) }),
    [t, i18n.language],
  )
  const lastErrors = useRef('')
  // Toutes les erreurs du schéma, pour nommer celles des propriétés non rendues.
  const [schemaErrors, setSchemaErrors] = useState<ErrorObject[]>([])
  const lastDetail = useRef('')
  // La dernière donnée remontée : JSON Forms rendra la même un instant plus tard.
  const emitted = useRef<string>('')
  const value = useMemo<SheetContextValue>(
    () => ({
      data,
      emit: (next) => {
        emitted.current = JSON.stringify(next)
        onChange(next)
      },
      saved,
      problems: new Map([...(problems ?? new Map<string, string[]>())].map(([k, v]) => [sheetPath(k), v])),
      locked: new Set((locked ?? []).map(sheetPath)),
      starred: new Set((starred ?? []).map(sheetPath)),
      marks: new Map([...(marks ?? new Map<string, string>())].map(([k, v]) => [sheetPath(k), v])),
      readOnly,
      editing,
      setEditing,
      variant,
      foldable,
      folded,
      settings: settings ?? {},
      base: base ?? {},
      conditionErrors: new Map(Object.entries(visibility?.errors ?? {})),
      rowAction,
      nameAddon,
      remarkPrefix: remarkPath ?? null,
      toggleFold: (name: string) =>
        setFolded((current) => {
          const next = new Set(current)
          if (next.has(name)) next.delete(name)
          else next.add(name)
          return next
        }),
    }),
    [data, onChange, saved, problems, locked, starred, marks, readOnly, editing, variant, foldable, folded, settings, base, visibility?.errors, rowAction, nameAddon, remarkPath],
  )
  // Une propriété cachée par sa condition n'est pas rendue ; sa valeur reste dans l'objet.
  const hiddenKey = (visibility?.hidden ?? []).join('\u0000')
  const shownUi = useMemo(() => withoutProperties(uischema, hiddenKey ? hiddenKey.split('\u0000') : []), [uischema, hiddenKey])
  const unshown = useMemo(
    () => unshownErrors(schemaErrors, controlLabels(shownUi), controlLabels(uischema), (error) => errorText(t, error)),
    [schemaErrors, shownUi, uischema, t],
  )
  return (
    <SheetContext.Provider value={value}>
      <div className={`pg-sheet pg-${variant}${rowAction ? ' has-row-actions' : ''}`} role="group" aria-label={label}>
        {visibility?.unavailable ? (
          <p className="pg-condition-unavailable small muted" role="status">
            {t('pgConditionUnavailable')}
          </p>
        ) : null}
        {!readOnly && unshown.length > 0 ? (
          <div className="banner banner-danger pg-unshown-errors" role="alert">
            <p>{t('pgUnshownErrors', { count: unshown.length })}</p>
            <ul>
              {unshown.map((error) => (
                <li key={error.name}>
                  {error.label !== error.name ? `${error.label} (` : null}
                  <code>{error.name || t('pgUnshownErrorsObject')}</code>
                  {error.label !== error.name ? ')' : null} : {error.message}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <JsonForms
          schema={sheetSchema}
          uischema={shownUi}
          data={data}
          renderers={SHEET_RENDERERS}
          cells={[]}
          readonly={readOnly}
          validationMode="ValidateAndShow"
          ajv={ajv}
          i18n={translations}
          onChange={({ data: next, errors }) => {
            const paths = errorPaths((errors ?? []) as unknown as ErrorObject[])
            const key = [...paths].sort().join('|')
            if (key !== lastErrors.current) {
              lastErrors.current = key
              onErrors?.(paths)
            }
            const all = (errors ?? []) as unknown as ErrorObject[]
            const detail = all.map((e) => `${e.instancePath} ${e.keyword} ${JSON.stringify(e.params)}`).join('|')
            if (detail !== lastDetail.current) {
              lastDetail.current = detail
              setSchemaErrors(all)
            }
            // JSON Forms rend aussi ses données au premier rendu, et rend après un délai ce
            // que la fiche a déjà remonté : seul un vrai changement remonte.
            const text = JSON.stringify(next ?? {})
            if (text !== JSON.stringify(data) && text !== emitted.current) onChange((next ?? {}) as Record<string, unknown>)
          }}
        />
      </div>
    </SheetContext.Provider>
  )
}

