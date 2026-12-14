import { useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratFilesFile, ContratFilesValueList } from '../apiClient'
import { Dialog } from './FilesDialogs'
import { obligationLabel, typeLabel, useApplyWrite, type SpecContext } from './filesSpec'
import { SCHEMA_MAX_BYTES, SCHEMA_MAX_COLUMNS, readSchemaColumns } from './schemaColumns'

// Importer des colonnes depuis un schéma (Gael, 14/12/2026) : à côté de « Coller depuis un
// tableur ». Le schéma se charge depuis un fichier (.json, .yaml, .yml) ou se colle depuis le
// presse-papiers ; l'écran montre les colonnes qu'il en tire, chacune décochable, et ce qui
// n'en devient pas une, avec la raison. Les colonnes cochées s'ajoutent à la fin du fichier
// en une seule écriture : toutes ou aucune.

/** Le texte d'un fichier choisi. FileReader : le même partout (navigateurs, jsdom). */
function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error ?? new Error('read'))
    reader.readAsText(file)
  })
}

const KB = 1024

export function SchemaColumnsDialog({ ctx, file, onClose }: { ctx: SpecContext; file: ContratFilesFile; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [text, setText] = useState('')
  const [loaded, setLoaded] = useState('')
  const [fileError, setFileError] = useState('')
  // Les colonnes décochées, par nom ; un autre texte les remet toutes cochées.
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(new Set())
  const read = useMemo(
    () =>
      text.trim()
        ? readSchemaColumns(text, {
            existing: file.columns.map((c) => c.name),
            existingLists: ctx.spec.spec.lists.map((l) => l.key),
            columnTypes: ctx.spec.column_types,
          })
        : null,
    [text, file.columns, ctx.spec.spec.lists, ctx.spec.column_types],
  )
  const reading = read?.ok ? read.reading : null
  const kept = (reading?.columns ?? []).filter((c) => !excluded.has(c.name))
  // Les listes nouvelles des seules colonnes cochées.
  const keptLists = (reading?.lists ?? []).filter((l) => kept.some((c) => c.list_key === l.key))
  const newLists = new Map((reading?.lists ?? []).map((l) => [l.key, l]))
  const tooMany = kept.length > SCHEMA_MAX_COLUMNS
  const add = useMutation({
    mutationFn: () => api.addContratFilesColumns(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, kept, keptLists),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const changeText = (value: string) => {
    setText(value)
    setExcluded(new Set())
  }
  const choose = async (chosen: File | undefined) => {
    setFileError('')
    if (!chosen) return
    if (chosen.size > SCHEMA_MAX_BYTES) {
      setFileError(t('contratFilesSchemaFileTooBig', { size: Math.ceil(chosen.size / KB), max: SCHEMA_MAX_BYTES / KB }))
      return
    }
    try {
      changeText(await readText(chosen))
      setLoaded(chosen.name)
    } catch {
      setFileError(t('contratFilesSchemaFileUnreadable', { name: chosen.name }))
    }
  }
  const toggle = (name: string, keep: boolean) => {
    const next = new Set(excluded)
    if (keep) next.delete(name)
    else next.add(name)
    setExcluded(next)
  }
  // Le numéro qu'aura chaque colonne cochée, à la suite de celles du fichier.
  const numbers = new Map(kept.map((c, rank) => [c.name, file.columns.length + rank + 1]))
  return (
    <Dialog
      title={t('contratFilesSchemaTitle', { file: file.name || file.key })}
      busy={add.isPending}
      canSave={kept.length > 0 && !tooMany}
      error={add.error}
      onSave={() => add.mutate()}
      onClose={onClose}
      saveLabel={t('contratFilesSchemaAdd', { count: kept.length })}
      className="contrat-files-paste-dialog"
    >
      <label className="field">
        <span className="field-label">{t('contratFilesSchemaFile')}</span>
        <input
          type="file"
          className="input"
          accept=".json,.yaml,.yml,application/json,application/yaml,text/yaml"
          onChange={(e) => {
            void choose(e.target.files?.[0])
            // Le même fichier, choisi à nouveau après une retouche, est relu.
            e.target.value = ''
          }}
        />
        {loaded ? <span className="field-hint">{t('contratFilesSchemaFileRead', { name: loaded })}</span> : null}
        {fileError ? <span className="field-error">{fileError}</span> : null}
      </label>
      <label className="field">
        <span className="field-label">{t('contratFilesSchemaText')}</span>
        <textarea
          className="input mono contrat-files-paste-text"
          aria-label={t('contratFilesSchemaText')}
          aria-describedby="contrat-files-schema-help"
          rows={8}
          autoFocus
          value={text}
          placeholder={t('contratFilesSchemaPlaceholder')}
          onChange={(e) => {
            changeText(e.target.value)
            setLoaded('')
          }}
        />
        <span className="field-hint" id="contrat-files-schema-help">
          {t('contratFilesSchemaHelp')}
        </span>
      </label>
      {read && !read.ok ? <p className="field-error">{t(`contratFilesSchemaError.${read.error}`, { detail: read.detail })}</p> : null}
      {reading ? (
        <>
          {reading.columns.length > 0 ? (
            <div className="contrat-files-columns-wrap">
              <table className="table contrat-files-table contrat-files-columns" aria-label={t('contratFilesSchemaPreview')}>
                <thead>
                  <tr>
                    <th>{t('contratFilesSchemaKeepHeader')}</th>
                    <th className="contrat-files-num">{t('contratFilesColumnNumber')}</th>
                    <th>{t('contratFilesColumnName')}</th>
                    <th>{t('contratFilesColumnType')}</th>
                    <th>{t('contratFilesColumnLength')}</th>
                    <th>{t('contratFilesColumnFormat')}</th>
                    <th>{t('contratFilesColumnObligation')}</th>
                    <th>{t('contratFilesColumnList')}</th>
                    <th>{t('contratFilesColumnExample')}</th>
                    <th>{t('contratFilesColumnDescription')}</th>
                  </tr>
                </thead>
                <tbody>
                  {reading.columns.map((column) => {
                    const keep = !excluded.has(column.name)
                    return (
                      <tr key={column.name} className={keep ? undefined : 'muted'}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={t('contratFilesSchemaKeep', { name: column.name })}
                            checked={keep}
                            onChange={(e) => toggle(column.name, e.target.checked)}
                          />
                        </td>
                        <td className="contrat-files-num mono">{numbers.get(column.name) ?? '—'}</td>
                        <td className="contrat-files-name">{column.name}</td>
                        <td>{typeLabel(t, column.type)}</td>
                        <td className="mono">{column.length ?? ''}</td>
                        <td className="mono contrat-files-clip" title={column.format}>
                          {column.format}
                        </td>
                        <td>{obligationLabel(t, column.obligation)}</td>
                        <ListCell list={newLists.get(column.list_key)} />
                        <td className="contrat-files-clip" title={column.example}>
                          {column.example}
                        </td>
                        <td className="contrat-files-clip" title={column.description}>
                          {column.description}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted">{t('contratFilesSchemaNone')}</p>
          )}
          {reading.inherited.length > 0 ? (
            <p className="field-hint">{t('contratFilesSchemaInherited', { parents: reading.inherited.join(', ') })}</p>
          ) : null}
          {reading.unlisted.length > 0 ? (
            <div className="stack stack-tight">
              <p className="field-hint">{t('contratFilesSchemaEnums')}</p>
              <ul className="stack stack-tight small" aria-label={t('contratFilesSchemaEnums')}>
                {reading.unlisted.map(({ name, values }) => (
                  <li key={name}>{t('contratFilesSchemaEnum', { name, values: values.join(', ') })}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {reading.skipped.length > 0 ? (
            <div className="stack stack-tight">
              <p className="field-label">{t('contratFilesSchemaSkipped')}</p>
              <ul className="stack stack-tight small" aria-label={t('contratFilesSchemaSkipped')}>
                {reading.skipped.map(({ name, reason, detail }) => (
                  <li key={name}>{t(`contratFilesSchemaSkip.${reason}`, { name, detail })}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {tooMany ? <p className="field-error">{t('contratFilesSchemaTooMany', { max: SCHEMA_MAX_COLUMNS })}</p> : null}
        </>
      ) : null}
    </Dialog>
  )
}

/** La liste nouvelle d'une colonne : sa clé et ses valeurs. */
function ListCell({ list }: { list: ContratFilesValueList | undefined }) {
  const { t } = useTranslation()
  if (!list) return <td />
  const values = list.values.map((v) => v.value).join(', ')
  return (
    <td className="contrat-files-clip" title={values}>
      {t('contratFilesSchemaNewList', { key: list.key, values })}
    </td>
  )
}
