import { useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { ContratFilesColumn, ContratFilesFile } from '../apiClient'
import { Dialog } from './FilesDialogs'
import { obligationLabel, typeLabel, useApplyWrite, type SpecContext } from './filesSpec'
import {
  IGNORED,
  PASTE_FIELDS,
  PASTE_MAX_ROWS,
  defaultTargets,
  looksLikeHeader,
  parseCells,
  pastedColumns,
  type PasteProblem,
  type PasteTarget,
} from './pasteColumns'

// Coller des colonnes depuis un tableur (complément de la fiche, ticket c568a195) : la
// personne colle les lignes du tableau des colonnes d'une spécification existante ; l'écran
// montre ce qu'il a compris (une ligne par colonne) et ce qui ne va pas, avant d'ajouter.
// Les colonnes s'ajoutent à la fin du fichier en une seule écriture : toutes ou aucune.

export function PasteColumnsDialog({ ctx, file, onClose }: { ctx: SpecContext; file: ContratFilesFile; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [text, setText] = useState('')
  const rows = useMemo(() => parseCells(text), [text])
  // L'en-tête et ce que sont les colonnes collées : déduits du texte, puis choisis.
  const [header, setHeader] = useState<boolean | null>(null)
  const [chosen, setChosen] = useState<PasteTarget[] | null>(null)
  const isHeader = header ?? (rows.length > 0 && looksLikeHeader(rows[0]))
  const targets = chosen ?? defaultTargets(rows, isHeader)
  const labels = (values: string[], label: (tr: TFunction, value: string) => string) => Object.fromEntries(values.map((v) => [v, label(t, v)]))
  const columns = pastedColumns(rows, isHeader, targets, {
    columnTypes: ctx.spec.column_types,
    obligations: ctx.spec.obligations,
    existing: file.columns.map((c) => c.name),
    typeLabels: labels(ctx.spec.column_types, typeLabel),
    obligationLabels: labels(ctx.spec.obligations, obligationLabel),
  })
  const tooMany = columns.length > PASTE_MAX_ROWS
  const blocked = columns.filter((c) => c.problems.length > 0).length
  const noName = !targets.includes('name')
  const add = useMutation({
    mutationFn: () =>
      api.addContratFilesColumns(
        ctx.spaceId,
        ctx.branchId,
        ctx.contractKey,
        ctx.version,
        file.key,
        columns.map((c) => c.column),
      ),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const changeText = (value: string) => {
    setText(value)
    // Un autre texte : l'en-tête et les colonnes sont à nouveau déduits.
    setHeader(null)
    setChosen(null)
  }
  const setTarget = (at: number, target: PasteTarget) =>
    setChosen(targets.map((current, rank) => (rank === at ? target : current === target && target !== IGNORED ? IGNORED : current)))
  return (
    <Dialog
      title={t('contratFilesPasteTitle', { file: file.name || file.key })}
      busy={add.isPending}
      canSave={columns.length > 0 && blocked === 0 && !tooMany && !noName}
      error={add.error}
      onSave={() => add.mutate()}
      onClose={onClose}
      saveLabel={t('contratFilesPasteAdd', { count: columns.length })}
      className="contrat-files-paste-dialog"
    >
      <label className="field">
        <span className="field-label">{t('contratFilesPasteText')}</span>
        <textarea
          className="input mono contrat-files-paste-text"
          aria-label={t('contratFilesPasteText')}
          aria-describedby="contrat-files-paste-help"
          rows={6}
          autoFocus
          value={text}
          placeholder={t('contratFilesPastePlaceholder')}
          onChange={(e) => changeText(e.target.value)}
        />
        <span className="field-hint" id="contrat-files-paste-help">
          {t('contratFilesPasteHelp')}
        </span>
      </label>
      {rows.length > 0 ? (
        <>
          <label className="row">
            <input type="checkbox" checked={isHeader} onChange={(e) => setHeader(e.target.checked)} />
            <span>{t('contratFilesPasteHeader')}</span>
          </label>
          <div className="contrat-files-columns-wrap">
            <table className="table contrat-files-table contrat-files-columns" aria-label={t('contratFilesPastePreview')}>
              <thead>
                <tr>
                  <th className="contrat-files-num">{t('contratFilesColumnNumber')}</th>
                  {targets.map((target, at) => (
                    <th key={at}>
                      <select
                        className="input"
                        aria-label={t('contratFilesPasteTarget', { number: at + 1, cell: isHeader ? (rows[0][at] ?? '') : '' })}
                        value={target}
                        onChange={(e) => setTarget(at, e.target.value as PasteTarget)}
                      >
                        {PASTE_FIELDS.map((field) => (
                          <option key={field} value={field}>
                            {t(`contratFilesPasteField.${field}`)}
                          </option>
                        ))}
                        <option value={IGNORED}>{t('contratFilesPasteIgnore')}</option>
                      </select>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {columns.slice(0, PASTE_MAX_ROWS).map(({ column, problems, formatFromLength }, rank) => {
                  const row = rows[rank + (isHeader ? 1 : 0)]
                  return (
                    <tr key={rank} className={problems.length > 0 ? 'contrat-files-row-warn' : undefined}>
                      <td className="contrat-files-num mono">{file.columns.length + rank + 1}</td>
                      {targets.map((target, at) => {
                        const raw = row[at] ?? ''
                        return (
                          <td key={at} className={target === IGNORED ? 'muted contrat-files-clip' : 'contrat-files-clip'} title={raw}>
                            {understood(t, target, raw, column, problems, formatFromLength)}
                          </td>
                        )
                      })}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <PasteProblems columns={columns} first={file.columns.length + 1} />
          {noName ? <p className="field-error">{t('contratFilesPasteNoName')}</p> : null}
          {tooMany ? <p className="field-error">{t('contratFilesPasteTooMany', { max: PASTE_MAX_ROWS })}</p> : null}
        </>
      ) : null}
    </Dialog>
  )
}

/** Ce que l'écran a compris d'une cellule : le type et l'obligation par leur libellé ; une
 * valeur non reconnue, ou une colonne ignorée, telle qu'elle a été collée. */
function understood(
  t: TFunction,
  target: PasteTarget,
  raw: string,
  column: ContratFilesColumn,
  problems: PasteProblem[],
  formatFromLength?: string,
): string {
  const unknown = (code: PasteProblem['code']) => problems.some((p) => p.code === code)
  if (target === 'type') return unknown('type_unknown') ? raw : typeLabel(t, column.type)
  if (target === 'obligation') return unknown('obligation_unknown') ? raw : obligationLabel(t, column.obligation)
  if (target === 'length') {
    if (unknown('length_invalid')) return raw
    const length = column.length != null ? String(column.length) : ''
    return formatFromLength ? t('contratFilesPasteLengthWithFormat', { length, format: formatFromLength }) : length
  }
  if (target === 'format') return column.format
  return raw
}

/** Les problèmes, une ligne par colonne en cause : son numéro, son nom, ce qui ne va pas. */
function PasteProblems({ columns, first }: { columns: { column: { name: string }; problems: PasteProblem[] }[]; first: number }) {
  const { t } = useTranslation()
  const lines = columns.flatMap(({ column, problems }, rank) =>
    problems.map((p) => ({ key: `${rank}-${p.code}`, number: first + rank, name: column.name, problem: p })),
  )
  if (lines.length === 0) return null
  return (
    <ul className="stack stack-tight field-error" aria-label={t('contratFilesPasteProblems')}>
      {lines.map(({ key, number, name, problem }) => (
        <li key={key}>
          {t('contratFilesPasteProblemAt', { number, name: name || '—' })} {t(`contratFilesPasteProblem.${problem.code}`, { value: problem.value })}
        </li>
      ))}
    </ul>
  )
}
