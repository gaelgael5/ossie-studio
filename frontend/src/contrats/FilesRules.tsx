import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type {
  ContratFilesCell,
  ContratFilesColumn,
  ContratFilesFile,
  ContratFilesRule,
  ContratFilesValueList,
  ContratSpecificationWrite,
} from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog, useChangedSinceOpen } from './FilesDialogs'
import { obligationLabel, useApplyWrite, type SpecContext } from './filesSpec'

// Colonne qui commande et règles par valeur (ticket docflow ec7c80e2, epic « Contrats de
// fichiers ») : Gael — « une colonne qui contient un codeEvent et les autres colonnes qui en
// fonction de ce codeEvent peuvent contenir certaines valeurs ». Une grille valeurs ×
// colonnes : pour chaque valeur, qui émet la ligne ; pour chaque colonne, obligation,
// valeurs et clés permises, note. Une case jamais réglée prend l'obligation par défaut de la
// colonne, et cela se voit. La colonne qui commande reste facultative ; la demande est
// générique.

/** La case d'une colonne pour une valeur : réglée, ou l'obligation par défaut. */
export interface EffectiveCell {
  cell: ContratFilesCell | null
  obligation: string
  /** L'obligation vient de la colonne (case non réglée, ou réglée sans obligation). */
  byDefault: boolean
}

export function effectiveCell(rule: ContratFilesRule | undefined, column: ContratFilesColumn): EffectiveCell {
  const cell = rule?.cells.find((c) => c.column === column.name) ?? null
  const obligation = cell?.obligation || column.obligation
  return { cell, obligation, byDefault: !cell?.obligation }
}

/** Les colonnes qui peuvent commander : celles qui ont une liste de valeurs. */
export function controlCandidates(file: ContratFilesFile): ContratFilesColumn[] {
  return file.columns.filter((c) => c.list_key)
}

export function RulesBlock({ ctx, file }: { ctx: SpecContext; file: ContratFilesFile }) {
  const { t } = useTranslation()
  const [view, setView] = useState<'grid' | 'reading'>('grid')
  const lists = new Map(ctx.spec.spec.lists.map((l) => [l.key, l]))
  const control = file.controlled_by ? file.columns.find((c) => c.name === file.controlled_by) : undefined
  const values = control?.list_key ? (lists.get(control.list_key)?.values ?? []) : []
  return (
    <section className="contrat-files-rules stack stack-tight" aria-label={t('contratFilesRulesOf', { file: file.name || file.key })}>
      <div className="row contrat-files-rules-head">
        <h4 className="contrat-files-subtitle">{t('contratFilesRules')}</h4>
        <ControlChoice ctx={ctx} file={file} />
      </div>
      {!control ? (
        <p className="muted">{t(controlCandidates(file).length > 0 ? 'contratFilesNoControl' : 'contratFilesNoControlCandidate')}</p>
      ) : values.length === 0 ? (
        <p className="muted">{t('contratFilesControlNoValue')}</p>
      ) : (
        <>
          <div className="tabs" role="tablist">
            <button type="button" role="tab" aria-selected={view === 'grid'} className={`tab${view === 'grid' ? ' active' : ''}`} onClick={() => setView('grid')}>
              {t('contratFilesRulesGrid')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'reading'}
              className={`tab${view === 'reading' ? ' active' : ''}`}
              onClick={() => setView('reading')}
            >
              {t('contratFilesRulesReading')}
            </button>
          </div>
          {view === 'grid' ? (
            <RulesGrid ctx={ctx} file={file} control={control} values={values.map((v) => v.value)} lists={lists} />
          ) : (
            <RuleReading ctx={ctx} file={file} control={control} values={values.map((v) => v.value)} lists={lists} />
          )}
        </>
      )}
    </section>
  )
}

/** Le choix de la colonne qui commande. En changer, ou la retirer, supprime les règles :
 * c'est confirmé d'abord quand il y en a. */
function ControlChoice({ ctx, file }: { ctx: SpecContext; file: ContratFilesFile }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [pending, setPending] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (column: string) => api.setContratFilesControl(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, column),
    onSuccess: async (written) => {
      setPending(null)
      await apply(written)
    },
  })
  const candidates = controlCandidates(file)
  if (!ctx.writable) {
    return file.controlled_by ? (
      <span>
        {t('contratFilesControl')} : <strong>{file.controlled_by}</strong>
      </span>
    ) : null
  }
  const choose = (column: string) => {
    if (column === file.controlled_by) return
    if (file.rules.length > 0) setPending(column)
    else save.mutate(column)
  }
  return (
    <div className="stack stack-tight">
      <label className="row contrat-files-inline-field">
        <span>{t('contratFilesControl')}</span>
        <select
          className="input"
          value={pending ?? file.controlled_by}
          disabled={save.isPending || (candidates.length === 0 && !file.controlled_by)}
          onChange={(e) => choose(e.target.value)}
        >
          <option value="">{t('contratFilesControlNone')}</option>
          {candidates.map((c) => (
            <option key={c.name} value={c.name}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      {pending !== null ? (
        <div className="row contrat-files-confirm" role="alert">
          <span>{t(pending ? 'contratFilesControlChangeConfirm' : 'contratFilesControlRemoveConfirm', { count: file.rules.length })}</span>
          <BusyButton type="button" className="btn btn-sm btn-danger" busy={save.isPending} busyText={t('contratSaving')} onClick={() => save.mutate(pending)}>
            {t('contratFilesControlConfirm')}
          </BusyButton>
          <button type="button" className="btn btn-sm" onClick={() => setPending(null)}>
            {t('cancelEdit')}
          </button>
        </div>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
    </div>
  )
}

// Le signe d'une case qui porte une note (lue au survol, et dans la lecture par valeur).
const NOTE_MARK = '\u270e'

const SHORT: Record<string, string> = { obligatoire: 'contratFilesCellRequired', facultative: 'contratFilesCellOptional', vide: 'contratFilesCellEmpty' }

function shortObligation(t: TFunction, obligation: string): string {
  return SHORT[obligation] ? t(SHORT[obligation]) : obligation
}

function RulesGrid({
  ctx,
  file,
  control,
  values,
  lists,
}: {
  ctx: SpecContext
  file: ContratFilesFile
  control: ContratFilesColumn
  values: string[]
  lists: Map<string, ContratFilesValueList>
}) {
  const { t } = useTranslation()
  // La case (valeur et colonne) ou la valeur (sans colonne) en cours de saisie.
  const [editing, setEditing] = useState<{ value: string; column?: ContratFilesColumn } | null>(null)
  const parties = new Map(ctx.spec.spec.parties.map((p) => [p.key, p.name || p.key]))
  const columns = file.columns.map((column, rank) => ({ column, rank })).filter(({ column }) => column.name !== control.name)
  return (
    <div className="stack stack-tight">
      <p className="contrat-files-legend muted">
        <span className="rule-mark is-obligatoire">{t('contratFilesCellRequired')}</span> {obligationLabel(t, 'obligatoire')} ·{' '}
        <span className="rule-mark is-facultative">{t('contratFilesCellOptional')}</span> {obligationLabel(t, 'facultative')} ·{' '}
        <span className="rule-mark is-vide">{t('contratFilesCellEmpty')}</span> {obligationLabel(t, 'vide')} ·{' '}
        <span className="rule-mark is-default">{t('contratFilesCellOptional')}</span> {t('contratFilesLegendDefault')}
      </p>
      <div className="contrat-files-grid-wrap">
        <table className="contrat-files-grid" aria-label={t('contratFilesGridOf', { file: file.name || file.key, column: control.name })}>
          <thead>
            <tr>
              <th className="rule-corner">
                {control.name}
                <span className="muted rule-sub">{t('contratFilesGridEmitter')}</span>
              </th>
              {columns.map(({ column, rank }) => (
                <th key={column.name} scope="col">
                  <span className="muted mono">{rank + 1}</span> {column.name}
                  <span className="muted rule-sub">{t('contratFilesGridDefault', { obligation: obligationLabel(t, column.obligation).toLowerCase() })}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {values.map((value) => {
              const rule = file.rules.find((r) => r.value === value)
              const header = (
                <>
                  <span className="mono rule-value-name">{value}</span>
                  {rule?.emitter ? <span className="pill rule-emitter">{parties.get(rule.emitter) ?? rule.emitter}</span> : <span className="muted rule-sub">{t('contratFilesNoRuleEmitter')}</span>}
                  {rule?.description ? (
                    <span className="muted rule-sub contrat-files-clip" title={rule.description}>
                      {rule.description}
                    </span>
                  ) : null}
                </>
              )
              return (
                <tr key={value}>
                  <th scope="row" className="rule-value">
                    {ctx.writable ? (
                      <button type="button" className="rule-value-btn" aria-label={t('contratFilesEditValue', { value })} onClick={() => setEditing({ value })}>
                        {header}
                      </button>
                    ) : (
                      header
                    )}
                  </th>
                  {columns.map(({ column }) => (
                    <RuleCell
                      key={column.name}
                      value={value}
                      column={column}
                      effective={effectiveCell(rule, column)}
                      lists={lists}
                      onEdit={ctx.writable ? () => setEditing({ value, column }) : undefined}
                    />
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {editing?.column ? (
        <CellDialog ctx={ctx} file={file} control={control} value={editing.value} column={editing.column} lists={lists} onClose={() => setEditing(null)} />
      ) : editing ? (
        <ValueDialog ctx={ctx} file={file} control={control} value={editing.value} values={values} lists={lists} onClose={() => setEditing(null)} />
      ) : null}
    </div>
  )
}

function RuleCell({
  value,
  column,
  effective,
  lists,
  onEdit,
}: {
  value: string
  column: ContratFilesColumn
  effective: EffectiveCell
  lists: Map<string, ContratFilesValueList>
  /** Absent : lecture seule. */
  onEdit?: () => void
}) {
  const { t } = useTranslation()
  const { cell, obligation, byDefault } = effective
  const restricted = cell && cell.values.length > 0 ? cell.values : null
  const keys = cell && cell.keys.length > 0 ? cell.keys : null
  const list = column.list_key ? lists.get(column.list_key) : undefined
  const title = [
    `${value} · ${column.name}`,
    `${obligationLabel(t, obligation)}${byDefault ? ` (${t('contratFilesByDefault')})` : ''}`,
    restricted ? `${t('contratFilesAllowedValues')} : ${restricted.join(', ')}` : list ? `${t('contratFilesAllowedValues')} : ${t('contratFilesAllValues')}` : '',
    keys ? `${t('contratFilesAllowedKeys')} : ${keys.join(', ')}` : '',
    cell?.note ?? '',
  ]
    .filter(Boolean)
    .join('\n')
  const body = (
    <>
      <span className={`rule-mark ${byDefault ? 'is-default' : `is-${obligation}`}`}>{shortObligation(t, obligation)}</span>
      {restricted ? <span className="rule-values mono">{restricted.join(', ')}</span> : null}
      {keys ? <span className="rule-values mono">{keys.join(', ')}</span> : null}
      {cell?.note ? (
        <span className="rule-note" aria-label={t('contratFilesNote')}>
          {NOTE_MARK}
        </span>
      ) : null}
    </>
  )
  return (
    <td className="rule-cell" title={title}>
      {onEdit ? (
        <button type="button" className="rule-cell-btn" aria-label={t('contratFilesEditCell', { column: column.name, value })} onClick={onEdit}>
          {body}
        </button>
      ) : (
        <span className="rule-cell-body">{body}</span>
      )}
    </td>
  )
}

// --- Saisie --------------------------------------------------------------------------------

function blankRule(value: string): ContratFilesRule {
  return { value, emitter: '', description: '', cells: [] }
}

function isBlankCell(cell: ContratFilesCell): boolean {
  return !cell.obligation && cell.values.length === 0 && cell.keys.length === 0 && !cell.note
}

/** La règle avec cette case : remplacée à sa place, ajoutée dans l'ordre des colonnes du
 * fichier, ou retirée quand elle ne dit plus rien (elle revient au défaut). */
function withCell(file: ContratFilesFile, rule: ContratFilesRule, cell: ContratFilesCell): ContratFilesRule {
  const at = rule.cells.findIndex((c) => c.column === cell.column)
  if (isBlankCell(cell)) return { ...rule, cells: rule.cells.filter((_, rank) => rank !== at) }
  if (at >= 0) return { ...rule, cells: rule.cells.map((c, rank) => (rank === at ? cell : c)) }
  const rank = (name: string) => file.columns.findIndex((c) => c.name === name)
  const before = rule.cells.findIndex((c) => rank(c.column) > rank(cell.column))
  const cells = [...rule.cells]
  cells.splice(before < 0 ? cells.length : before, 0, cell)
  return { ...rule, cells }
}

/** Écrit la règle d'une valeur ; une règle qui ne dit plus rien est effacée (ou rien n'est
 * écrit si elle n'existait pas). */
function writeRule(ctx: SpecContext, file: ContratFilesFile, rule: ContratFilesRule): Promise<ContratSpecificationWrite | null> {
  if (rule.emitter || rule.description || rule.cells.length > 0) {
    return api.putContratFilesRule(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, rule)
  }
  if (file.rules.some((r) => r.value === rule.value)) {
    return api.dropContratFilesRule(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, rule.value)
  }
  return Promise.resolve(null)
}

function toggled(items: string[], item: string, on: boolean): string[] {
  return on ? [...items.filter((i) => i !== item), item] : items.filter((i) => i !== item)
}

const CELL_OBLIGATIONS = ['', 'obligatoire', 'facultative', 'vide']

/** Une case : obligation (ou celle de la colonne), valeurs permises cochées dans la liste de
 * la colonne, clés permises cochées dans son catalogue, note. Rien d'autre ne peut se
 * choisir, et une valeur ne se choisit qu'une fois (critère 9). */
function CellDialog({
  ctx,
  file,
  control,
  value,
  column,
  lists,
  onClose,
}: {
  ctx: SpecContext
  file: ContratFilesFile
  control: ContratFilesColumn
  value: string
  column: ContratFilesColumn
  lists: Map<string, ContratFilesValueList>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const rule = file.rules.find((r) => r.value === value)
  const current = rule?.cells.find((c) => c.column === column.name)
  const [obligation, setObligation] = useState(current?.obligation ?? '')
  const [values, setValues] = useState<string[]>(current?.values ?? [])
  const [keys, setKeys] = useState<string[]>(current?.keys ?? [])
  const [note, setNote] = useState(current?.note ?? '')
  const list = column.list_key ? lists.get(column.list_key) : undefined
  const catalog = column.multiple?.pair ? column.multiple.keys : []
  // Une colonne qui doit rester vide n'a ni valeurs ni clés permises.
  const empty = obligation === 'vide'
  const save = useMutation({
    mutationFn: () =>
      writeRule(
        ctx,
        file,
        withCell(file, rule ?? blankRule(value), {
          column: column.name,
          obligation,
          // Dans l'ordre de la liste et du catalogue, quel que soit l'ordre des clics.
          values: empty || !list ? [] : list.values.map((v) => v.value).filter((v) => values.includes(v)),
          keys: empty ? [] : catalog.map((k) => k.key).filter((k) => keys.includes(k)),
          note: note.trim(),
        }),
      ),
    onSuccess: async (written) => {
      if (written) await apply(written)
      onClose()
    },
  })
  const defaultLabel = t('contratFilesCellDefault', { obligation: obligationLabel(t, column.obligation).toLowerCase() })
  const dirty = useChangedSinceOpen({ obligation, values, keys, note })
  return (
    <Dialog
      title={t('contratFilesCellTitle', { column: column.name, control: control.name, value })}
      busy={save.isPending}
      canSave
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      <fieldset className="contrat-files-fieldset">
        <legend className="field-label">{t('contratFilesColumnObligation')}</legend>
        <div className="row contrat-files-checks">
          {CELL_OBLIGATIONS.map((o) => (
            <label key={o || 'default'} className="check">
              <input type="radio" name="rule-cell-obligation" checked={obligation === o} onChange={() => setObligation(o)} />
              <span>{o ? obligationLabel(t, o) : defaultLabel}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {list ? (
        <fieldset className="contrat-files-fieldset stack stack-tight" disabled={empty}>
          <legend className="field-label">{t('contratFilesAllowedValues')}</legend>
          <span className="field-hint">{empty ? t('contratFilesCellEmptyHelp') : t('contratFilesCellValuesHelp', { list: list.name || list.key })}</span>
          {list.values.length === 0 ? <p className="muted small">{t('contratFilesNoValue')}</p> : null}
          <div className="row contrat-files-checks">
            {list.values.map((v) => (
              <label key={v.value} className="check" title={v.description || undefined}>
                <input type="checkbox" checked={values.includes(v.value)} onChange={(e) => setValues(toggled(values, v.value, e.target.checked))} />
                <span className="mono">{v.value}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : null}
      {catalog.length > 0 ? (
        <fieldset className="contrat-files-fieldset stack stack-tight" disabled={empty}>
          <legend className="field-label">{t('contratFilesAllowedKeys')}</legend>
          <span className="field-hint">{empty ? t('contratFilesCellEmptyHelp') : t('contratFilesCellKeysHelp')}</span>
          <div className="row contrat-files-checks">
            {catalog.map((k) => (
              <label key={k.key} className="check" title={k.description || undefined}>
                <input type="checkbox" checked={keys.includes(k.key)} onChange={(e) => setKeys(toggled(keys, k.key, e.target.checked))} />
                <span className="mono">{k.key}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : null}
      {!list && catalog.length === 0 ? <p className="muted small">{t('contratFilesCellNoList')}</p> : null}
      <label className="field">
        <span className="field-label">{t('contratFilesNote')}</span>
        <textarea className="input" rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
    </Dialog>
  )
}

/** Une valeur : qui l'émet et sa description ; copier ses cases vers d'autres valeurs ;
 * effacer ses règles. */
function ValueDialog({
  ctx,
  file,
  control,
  value,
  values,
  lists,
  onClose,
}: {
  ctx: SpecContext
  file: ContratFilesFile
  control: ContratFilesColumn
  value: string
  values: string[]
  lists: Map<string, ContratFilesValueList>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const rule = file.rules.find((r) => r.value === value)
  const [emitter, setEmitter] = useState(rule?.emitter ?? '')
  const [description, setDescription] = useState(rule?.description ?? '')
  const [targets, setTargets] = useState<string[]>([])
  const [clearing, setClearing] = useState(false)
  const done = async (written: ContratSpecificationWrite | null) => {
    if (written) await apply(written)
    onClose()
  }
  const save = useMutation({
    mutationFn: () => writeRule(ctx, file, { ...(rule ?? blankRule(value)), emitter, description: description.trim() }),
    onSuccess: done,
  })
  const copy = useMutation({
    mutationFn: () =>
      api.copyContratFilesRule(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, value, values.filter((v) => targets.includes(v))),
    onSuccess: done,
  })
  const clear = useMutation({
    mutationFn: () => api.dropContratFilesRule(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, value),
    onSuccess: done,
  })
  const busy = save.isPending || copy.isPending || clear.isPending
  const others = values.filter((v) => v !== value)
  const listed = control.list_key ? lists.get(control.list_key)?.values.find((v) => v.value === value)?.description : ''
  // Seuls l'émetteur et la description partent avec « Enregistrer » : les valeurs cochées pour
  // une copie sont le choix d'une autre action, pas une saisie à enregistrer.
  const dirty = useChangedSinceOpen({ emitter, description })
  return (
    <Dialog
      title={t('contratFilesValueTitle', { column: control.name, value })}
      busy={save.isPending}
      canSave={!busy}
      error={save.error ?? copy.error ?? clear.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      {listed ? <p className="muted small">{listed}</p> : null}
      <div className="contrat-files-form-grid">
        <label className="field">
          <span className="field-label">{t('contratFilesRuleEmitter')}</span>
          <select className="input" value={emitter} onChange={(e) => setEmitter(e.target.value)}>
            <option value="">{t('contratFilesNoRuleEmitter')}</option>
            {ctx.spec.spec.parties.map((p) => (
              <option key={p.key} value={p.key}>
                {p.name || p.key}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesRuleDescription')}</span>
          <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
      </div>
      {rule && rule.cells.length > 0 && others.length > 0 ? (
        <fieldset className="contrat-files-fieldset stack stack-tight">
          <legend className="field-label">{t('contratFilesCopyLegend', { value })}</legend>
          <span className="field-hint">{t('contratFilesCopyHelp')}</span>
          <div className="row contrat-files-checks">
            {others.map((v) => (
              <label key={v} className="check">
                <input type="checkbox" checked={targets.includes(v)} onChange={(e) => setTargets(toggled(targets, v, e.target.checked))} />
                <span className="mono">{v}</span>
              </label>
            ))}
          </div>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={copy.isPending}
              busyText={t('contratSaving')}
              disabled={targets.length === 0 || busy}
              onClick={() => copy.mutate()}
            >
              {t('contratFilesCopyTo', { count: targets.length })}
            </BusyButton>
          </div>
        </fieldset>
      ) : null}
      {rule ? (
        clearing ? (
          <div className="row contrat-files-confirm" role="alert">
            <span>{t('contratFilesClearConfirm', { value })}</span>
            <BusyButton type="button" className="btn btn-sm btn-danger" busy={clear.isPending} busyText={t('contratSaving')} onClick={() => clear.mutate()}>
              {t('contratFilesControlConfirm')}
            </BusyButton>
            <button type="button" className="btn btn-sm" onClick={() => setClearing(false)}>
              {t('cancelEdit')}
            </button>
          </div>
        ) : (
          <div className="row">
            <button type="button" className="btn btn-sm btn-danger" disabled={busy} onClick={() => setClearing(true)}>
              {t('contratFilesClearRules')}
            </button>
          </div>
        )
      ) : null}
    </Dialog>
  )
}

function RuleReading({
  ctx,
  file,
  control,
  values,
  lists,
}: {
  ctx: SpecContext
  file: ContratFilesFile
  control: ContratFilesColumn
  values: string[]
  lists: Map<string, ContratFilesValueList>
}) {
  const { t } = useTranslation()
  const [value, setValue] = useState(values[0])
  const current = values.includes(value) ? value : values[0]
  const rule = file.rules.find((r) => r.value === current)
  const parties = new Map(ctx.spec.spec.parties.map((p) => [p.key, p.name || p.key]))
  const description = control.list_key ? lists.get(control.list_key)?.values.find((v) => v.value === current)?.description : ''
  return (
    <div className="stack stack-tight">
      <label className="row contrat-files-inline-field">
        <span>{t('contratFilesReadingValue', { column: control.name })}</span>
        <select className="input mono" value={current} onChange={(e) => setValue(e.target.value)}>
          {values.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </label>
      <div className="contrat-files-reading stack stack-tight">
        <h5 className="contrat-files-reading-title">
          <span className="mono">{control.name} = {current}</span>
          {description ? <span className="muted"> — {description}</span> : null}
        </h5>
        <p>
          {rule?.emitter ? t('contratFilesEmittedBy', { party: parties.get(rule.emitter) ?? rule.emitter }) : <span className="muted">{t('contratFilesNoRuleEmitter')}</span>}
          {rule?.description ? <span> · {rule.description}</span> : null}
        </p>
        <table className="table contrat-files-table" aria-label={t('contratFilesReadingOf', { value: current })}>
          <thead>
            <tr>
              <th className="contrat-files-num">{t('contratFilesColumnNumber')}</th>
              <th>{t('contratFilesColumnName')}</th>
              <th>{t('contratFilesColumnObligation')}</th>
              <th>{t('contratFilesAllowedValues')}</th>
              <th>{t('contratFilesAllowedKeys')}</th>
              <th>{t('contratFilesNote')}</th>
            </tr>
          </thead>
          <tbody>
            {file.columns.map((column, rank) => {
              const { cell, obligation, byDefault } = effectiveCell(rule, column)
              const list = column.list_key ? lists.get(column.list_key) : undefined
              const isControl = column.name === control.name
              const pairs = column.multiple?.pair ? column.multiple.keys.map((k) => k.key) : []
              // Une colonne qui doit rester vide n'a ni valeurs ni clés permises.
              const empty = obligation === 'vide'
              return (
                <tr key={column.name}>
                  <td className="contrat-files-num mono">{rank + 1}</td>
                  <td className="contrat-files-name">{column.name}</td>
                  <td className={byDefault ? 'muted rule-by-default' : undefined}>
                    {obligationLabel(t, obligation)}
                    {byDefault ? ` (${t('contratFilesByDefault')})` : ''}
                  </td>
                  <td className="mono">
                    {isControl ? (
                      current
                    ) : empty ? (
                      <span className="muted">—</span>
                    ) : cell && cell.values.length > 0 ? (
                      cell.values.join(', ')
                    ) : list ? (
                      <span className="muted">{t('contratFilesAllOf', { list: list.name || list.key })}</span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td className="mono">
                    {!empty && cell && cell.keys.length > 0 ? (
                      cell.keys.join(', ')
                    ) : !empty && pairs.length > 0 ? (
                      <span className="muted">{t('contratFilesAllKeys')}</span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td>{cell?.note ?? ''}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
