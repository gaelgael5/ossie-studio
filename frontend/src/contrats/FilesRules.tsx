import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { ContratFilesCell, ContratFilesColumn, ContratFilesFile, ContratFilesRule, ContratFilesValueList } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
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
              return (
                <tr key={value}>
                  <th scope="row" className="rule-value">
                    <span className="mono rule-value-name">{value}</span>
                    {rule?.emitter ? <span className="pill rule-emitter">{parties.get(rule.emitter) ?? rule.emitter}</span> : <span className="muted rule-sub">{t('contratFilesNoRuleEmitter')}</span>}
                    {rule?.description ? (
                      <span className="muted rule-sub contrat-files-clip" title={rule.description}>
                        {rule.description}
                      </span>
                    ) : null}
                  </th>
                  {columns.map(({ column }) => (
                    <RuleCell key={column.name} value={value} column={column} effective={effectiveCell(rule, column)} lists={lists} />
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function RuleCell({
  value,
  column,
  effective,
  lists,
}: {
  value: string
  column: ContratFilesColumn
  effective: EffectiveCell
  lists: Map<string, ContratFilesValueList>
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
      <span className="rule-cell-body">{body}</span>
    </td>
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
