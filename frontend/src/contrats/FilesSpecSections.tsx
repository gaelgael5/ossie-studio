import { useState, type ReactNode } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type { ContratColumnMetadata, ContratDetail, ContratFilesColumn, ContratFilesFile, ContratFilesProblem, ContratFilesShape, ContratFilesValueList, ContratReferenceChoices } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { ColumnDialog, FileDialog, ListDialog } from './FilesDialogs'
import { ReferenceLink, metadataOf, useReferenceChoices } from './FilesMetadata'
import { PasteColumnsDialog } from './FilesPasteDialog'
import { SchemaColumnsDialog } from './FilesSchemaDialog'
import { RulesBlock } from './FilesRules'
import { VersionsPanel } from './FilesVersions'
import {
  obligationLabel,
  problemsUnder,
  problemText,
  separatorLabel,
  specQueryKey,
  typeLabel,
  useApplyWrite,
  type SpecContext,
} from './filesSpec'

// Fiche d'un contrat de fichiers (ticket c568a195, epic « Contrats de fichiers ») : le corps
// de la fiche décrit des fichiers au lieu de versions déposées. Gael : « je voudrais
// qu'Ossie puisse enregistrer les formats des colonnes [...] et pour chaque cas être capable
// de spécifier les valeurs possibles des champs » — avec des écrans, personne n'écrit de
// YAML. Les parties, les fichiers (forme, colonnes dans l'ordre) et les listes de valeurs ;
// chaque écriture va dans le brouillon et rend le contenu écrit. La fiche montre la dernière
// version, ou celle choisie dans la liste des versions (ticket 7a284a06) : une ancienne
// version est figée, en lecture seule. Le vocabulaire reste générique : l'écran sert tout
// contrat de fichiers.

export function FilesSpecSections({
  spaceId,
  branchId,
  contract,
  editable,
  initialVersion = null,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  /** La version demandée par l'adresse (`?version=`), sinon la dernière. */
  initialVersion?: string | null
}) {
  // La version choisie dans la liste ; aucune : la dernière (y compris après en avoir créé une).
  const [chosen, setChosen] = useState<string | null>(initialVersion)
  const latest = contract.versions.at(-1)?.name ?? null
  if (latest === null) return <FirstVersion spaceId={spaceId} branchId={branchId} contract={contract} editable={editable} />
  const version = chosen !== null && contract.versions.some((v) => v.name === chosen) ? chosen : latest
  return (
    <>
      <VersionsPanel
        spaceId={spaceId}
        branchId={branchId}
        contract={contract}
        editable={editable}
        shown={version}
        onShow={(name) => setChosen(name)}
      />
      <Specification key={version} spaceId={spaceId} branchId={branchId} contract={contract} editable={editable} version={version} />
    </>
  )
}

function FirstVersion({ spaceId, branchId, contract, editable }: { spaceId: string; branchId: string; contract: ContratDetail; editable: boolean }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(spaceId, branchId, contract.key)
  const [name, setName] = useState(contract.next_version ?? 'v1')
  const create = useMutation({
    mutationFn: () => api.createContratFilesVersion(spaceId, branchId, contract.key, name.trim()),
    onSuccess: apply,
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratFilesSpec')}>
      <h2 className="panel-label">{t('contratFilesSpec')}</h2>
      <p className="muted">{t('contratFilesNoVersion')}</p>
      {editable ? (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate()
          }}
        >
          <input className="input mono" aria-label={t('contratFilesVersionName')} value={name} onChange={(e) => setName(e.target.value)} />
          <BusyButton type="submit" className="btn btn-primary btn-sm" busy={create.isPending} busyText={t('contratSaving')} disabled={!name.trim()}>
            {t('contratFilesCreateFirstVersion')}
          </BusyButton>
        </form>
      ) : null}
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
    </section>
  )
}

function Specification({
  spaceId,
  branchId,
  contract,
  editable,
  version,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  version: string
}) {
  const { t } = useTranslation()
  const query = useQuery({
    queryKey: specQueryKey(spaceId, branchId, contract.key, version),
    queryFn: () => api.getContratSpecification(spaceId, branchId, contract.key, version),
  })
  const spec = query.data
  if (!spec) {
    return (
      <section className="panel stack stack-tight" aria-label={t('contratFilesSpec')}>
        <h2 className="panel-label">{t('contratFilesSpec')}</h2>
        <ErrorList messages={query.error ? errorMessages(t, query.error) : []} />
        {query.isPending ? <p className="muted">{t('loading')}</p> : null}
      </section>
    )
  }
  const ctx: SpecContext = { spaceId, branchId, contractKey: contract.key, version, spec, writable: editable && !spec.frozen }
  return (
    <>
      <PartiesSection ctx={ctx} />
      <FilesSection ctx={ctx} />
      <ListsSection ctx={ctx} />
    </>
  )
}

/** Une confirmation sur place : « Retirer ? » puis Retirer / Annuler. */
function ConfirmRemove({ label, busy, onConfirm, onCancel }: { label: string; busy: boolean; onConfirm: () => void; onCancel: () => void }) {
  const { t } = useTranslation()
  return (
    <span className="row contrat-files-confirm">
      <span className="muted small">{label}</span>
      <BusyButton type="button" className="btn btn-sm btn-danger" busy={busy} busyText={t('contratDeleting')} onClick={onConfirm}>
        {t('contratFilesConfirmRemove')}
      </BusyButton>
      <button type="button" className="btn btn-sm" onClick={onCancel}>
        {t('cancelEdit')}
      </button>
    </span>
  )
}

function ProblemList({ problems }: { problems: ContratFilesProblem[] }) {
  const { t } = useTranslation()
  if (problems.length === 0) return null
  return (
    <ul className="carto-model-warn small">
      {problems.map((p) => (
        <li key={`${p.code}-${p.where}-${p.detail}`}>{problemText(t, p)}</li>
      ))}
    </ul>
  )
}

// --- Parties ----------------------------------------------------------------------------

function PartiesSection({ ctx }: { ctx: SpecContext }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const parties = ctx.spec.spec.parties
  // La partie dont on change le nom, ou celle qu'on ajoute (`create`).
  const [form, setForm] = useState<{ key: string; name: string; create: boolean } | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)
  const put = useMutation({
    mutationFn: (party: { key: string; name: string; create: boolean }) =>
      api.putContratFilesParty(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, party.key.trim(), {
        name: party.name.trim(),
        create: party.create,
      }),
    onSuccess: async (written) => {
      setForm(null)
      await apply(written)
    },
  })
  const drop = useMutation({
    mutationFn: (key: string) => api.dropContratFilesParty(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, key),
    onSuccess: async (written) => {
      setConfirming(null)
      await apply(written)
    },
  })
  const editing = form && !form.create ? form.key : null
  return (
    <section className="panel stack stack-tight" aria-label={t('contratFilesParties')}>
      <div className="row">
        <h2 className="panel-label">{t('contratFilesParties')}</h2>
        {ctx.writable && form === null ? (
          <button type="button" className="btn btn-sm" onClick={() => setForm({ key: '', name: '', create: true })}>
            {t('contratFilesAddParty')}
          </button>
        ) : null}
      </div>
      <ProblemList problems={problemsUnder(ctx.spec.problems, 'parties')} />
      {parties.length === 0 && !form?.create ? <p className="muted">{t('contratFilesNoParty')}</p> : null}
      {parties.length > 0 ? (
        <div className="table-wrap">
          <table className="table contrat-files-table">
            <thead>
              <tr>
                <th>{t('contratFilesPartyKey')}</th>
                <th>{t('contratFilesPartyName')}</th>
                {ctx.writable ? <th>{t('contratFilesActions')}</th> : null}
              </tr>
            </thead>
            <tbody>
              {parties.map((party, rank) => (
                <tr key={`${rank}-${party.key}`}>
                  <td className="mono">{party.key}</td>
                  <td>
                    {editing === party.key && form ? (
                      <input
                        className="input"
                        aria-label={t('contratFilesPartyName')}
                        value={form.name}
                        autoFocus
                        onChange={(e) => setForm({ ...form, name: e.target.value })}
                      />
                    ) : (
                      party.name
                    )}
                  </td>
                  {ctx.writable ? (
                    <td>
                      {editing === party.key && form ? (
                        <span className="row">
                          <BusyButton type="button" className="btn btn-sm btn-primary" busy={put.isPending} busyText={t('contratSaving')} onClick={() => put.mutate(form)}>
                            {t('save')}
                          </BusyButton>
                          <button type="button" className="btn btn-sm" onClick={() => setForm(null)}>
                            {t('cancelEdit')}
                          </button>
                        </span>
                      ) : confirming === party.key ? (
                        <ConfirmRemove
                          label={t('contratFilesRemoveConfirm')}
                          busy={drop.isPending}
                          onConfirm={() => drop.mutate(party.key)}
                          onCancel={() => setConfirming(null)}
                        />
                      ) : (
                        <span className="row">
                          <IconButton
                            icon="edit"
                            label={t('contratFilesEditParty', { name: party.name || party.key })}
                            onClick={() => setForm({ key: party.key, name: party.name, create: false })}
                          />
                          <IconButton
                            icon="delete"
                            label={t('contratFilesRemoveParty', { name: party.name || party.key })}
                            onClick={() => setConfirming(party.key)}
                          />
                        </span>
                      )}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {form?.create ? (
        <form
          className="row contrat-files-inline-form"
          aria-label={t('contratFilesAddParty')}
          onSubmit={(e) => {
            e.preventDefault()
            put.mutate(form)
          }}
        >
          <input
            className="input mono"
            aria-label={t('contratFilesPartyKey')}
            placeholder={t('contratFilesPartyKey')}
            value={form.key}
            autoFocus
            onChange={(e) => setForm({ ...form, key: e.target.value.toLowerCase() })}
          />
          <input
            className="input"
            aria-label={t('contratFilesPartyName')}
            placeholder={t('contratFilesPartyName')}
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <BusyButton type="submit" className="btn btn-sm btn-primary" busy={put.isPending} busyText={t('contratSaving')} disabled={!form.key.trim()}>
            {t('contratFilesAdd')}
          </BusyButton>
          <button type="button" className="btn btn-sm" onClick={() => setForm(null)}>
            {t('cancelEdit')}
          </button>
          <span className="muted small">{t('contratFilesKeyHelp')}</span>
        </form>
      ) : null}
      <ErrorList messages={[put.error, drop.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
    </section>
  )
}

// --- Fichiers ---------------------------------------------------------------------------

function FilesSection({ ctx }: { ctx: SpecContext }) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const files = ctx.spec.spec.files
  return (
    <section className="panel stack" aria-label={t('contratFilesFiles')}>
      <div className="row">
        <h2 className="panel-label">{t('contratFilesFiles')}</h2>
        {ctx.writable ? (
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            {t('contratFilesAddFile')}
          </button>
        ) : null}
      </div>
      <ProblemList problems={ctx.spec.problems.filter((p) => p.where === 'fichiers')} />
      {files.length === 0 ? <p className="muted">{t('contratFilesNoFile')}</p> : null}
      {files.map((file, index) => (
        <FileBlock key={`${index}-${file.key}`} ctx={ctx} file={file} index={index} />
      ))}
      {adding ? <FileDialog ctx={ctx} file={null} onClose={() => setAdding(false)} /> : null}
    </section>
  )
}

/** La forme d'un fichier en une phrase : séparateur, encodage, en-tête, guillemets. */
export function shapeSummary(t: TFunction, shape: ContratFilesShape): string {
  const parts = [
    t('contratFilesShapeSeparator', { separator: separatorLabel(t, shape.separator) }),
    shape.bom ? `${shape.encoding} ${t('contratFilesShapeBom')}` : shape.encoding,
    shape.header ? t('contratFilesShapeHeader') : t('contratFilesShapeNoHeader'),
  ]
  if (shape.quote) parts.push(t('contratFilesShapeQuote', { quote: `« ${shape.quote} »` }))
  if (shape.escape) {
    parts.push(shape.escape === shape.quote ? t('contratFilesShapeEscapeDoubled') : t('contratFilesShapeEscape', { escape: `« ${shape.escape} »` }))
  }
  return parts.join(' · ')
}

function FileBlock({ ctx, file, index }: { ctx: SpecContext; file: ContratFilesFile; index: number }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const drop = useMutation({
    mutationFn: () => api.dropContratFilesFile(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key),
    onSuccess: apply,
  })
  const where = `fichiers[${index}]`
  const own = problemsUnder(ctx.spec.problems, where).filter((p) => !p.where.startsWith(`${where}.colonnes[`))
  const parties = new Map(ctx.spec.spec.parties.map((p) => [p.key, p.name || p.key]))
  return (
    <article className="contrat-files-file stack stack-tight" aria-label={file.name || file.key}>
      <div className="row">
        <h3 className="contrat-files-file-title">{file.name || file.key}</h3>
        <span className="pill carto-key">{file.key}</span>
        {ctx.writable ? (
          confirming ? (
            <ConfirmRemove label={t('contratFilesRemoveFileConfirm')} busy={drop.isPending} onConfirm={() => drop.mutate()} onCancel={() => setConfirming(false)} />
          ) : (
            <span className="row">
              <button type="button" className="btn btn-sm" onClick={() => setEditing(true)}>
                {t('contratFilesEditFile')}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
                {t('contratFilesRemoveFile')}
              </button>
            </span>
          )
        ) : null}
      </div>
      {file.description ? <p className="contrat-files-text">{file.description}</p> : null}
      <dl className="contrat-files-props">
        <dt>{t('contratFilesEmitters')}</dt>
        <dd>{file.emitters.length > 0 ? file.emitters.map((e) => parties.get(e) ?? e).join(', ') : <span className="muted">{t('contratFilesNoEmitter')}</span>}</dd>
        <dt>{t('contratFilesNamePattern')}</dt>
        <dd className="mono">{file.name_pattern || <span className="muted">—</span>}</dd>
        <dt>{t('contratFilesShape')}</dt>
        <dd>{shapeSummary(t, file.shape)}</dd>
      </dl>
      <ProblemList problems={own} />
      <ErrorList messages={drop.error ? errorMessages(t, drop.error) : []} />
      <ColumnsTable ctx={ctx} file={file} index={index} />
      <RulesBlock ctx={ctx} file={file} />
      {editing ? <FileDialog ctx={ctx} file={file} onClose={() => setEditing(false)} /> : null}
    </article>
  )
}

// --- Colonnes ---------------------------------------------------------------------------

// Au-delà, un champ de recherche aide à retrouver une colonne (critère 10 : un fichier de
// plusieurs dizaines de colonnes se parcourt sans peine).
const FILTER_FROM = 12

function ColumnsTable({ ctx, file, index }: { ctx: SpecContext; file: ContratFilesFile; index: number }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [filter, setFilter] = useState('')
  // La colonne modifiée ; « new » : une colonne ajoutée.
  const [editing, setEditing] = useState<ContratFilesColumn | 'new' | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)
  const [pasting, setPasting] = useState(false)
  const [importing, setImporting] = useState(false)
  const move = useMutation({
    mutationFn: ({ name, position }: { name: string; position: number }) =>
      api.moveContratFilesColumn(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, name, position),
    onSuccess: apply,
  })
  const drop = useMutation({
    mutationFn: (name: string) => api.dropContratFilesColumn(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, name),
    onSuccess: async (written) => {
      setConfirming(null)
      await apply(written)
    },
  })
  const lists = new Map(ctx.spec.spec.lists.map((l) => [l.key, l]))
  const needle = filter.trim().toLowerCase()
  const rows = file.columns
    .map((column, rank) => ({ column, rank }))
    .filter(({ column }) => !needle || column.name.toLowerCase().includes(needle) || column.description.toLowerCase().includes(needle))
  const busy = move.isPending || drop.isPending
  const width = ctx.writable ? 11 : 10
  // Les libellés des cibles des références (ticket f48544d8) ; sans eux, la désignation.
  const choices = useReferenceChoices(ctx.spaceId, ctx.branchId)
  return (
    <div className="stack stack-tight">
      <div className="row">
        <h4 className="contrat-files-subtitle">{t('contratFilesColumnsCount', { count: file.columns.length })}</h4>
        {file.columns.length > FILTER_FROM ? (
          <input
            className="input contrat-files-filter"
            type="search"
            aria-label={t('contratFilesFilterColumns')}
            placeholder={t('contratFilesFilterColumns')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        ) : null}
      </div>
      {file.columns.length === 0 ? <p className="muted">{t('contratFilesNoColumn')}</p> : null}
      {file.columns.length > 0 ? (
        <div className="contrat-files-columns-wrap">
          <table className="table contrat-files-table contrat-files-columns" aria-label={t('contratFilesColumnsOf', { file: file.name || file.key })}>
            <thead>
              <tr>
                <th className="contrat-files-num">{t('contratFilesColumnNumber')}</th>
                <th>{t('contratFilesColumnName')}</th>
                <th>{t('contratFilesColumnType')}</th>
                <th>{t('contratFilesColumnLength')}</th>
                <th>{t('contratFilesColumnFormat')}</th>
                <th>{t('contratFilesColumnObligation')}</th>
                <th>{t('contratFilesColumnList')}</th>
                <th>{t('contratFilesColumnExample')}</th>
                <th>{t('contratFilesColumnDescription')}</th>
                <th>{t('contratFilesMetadata')}</th>
                {ctx.writable ? <th>{t('contratFilesActions')}</th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map(({ column, rank }) => {
                const problems = problemsUnder(ctx.spec.problems, `fichiers[${index}].colonnes[${rank}]`)
                return (
                  <ColumnRows
                    // Le rang avec le nom : un contenu retouché à la main peut répéter un nom.
                    key={`${rank}-${column.name}`}
                    ctx={ctx}
                    column={column}
                    rank={rank}
                    last={rank === file.columns.length - 1}
                    width={width}
                    lists={lists}
                    metadata={
                      <MetadataCell items={metadataOf(ctx, file.key, column.name)} choices={choices.data} />
                    }
                    problems={problems}
                    canMove={!needle && !busy}
                    confirming={confirming === column.name}
                    removing={drop.isPending && drop.variables === column.name}
                    onMove={(position) => move.mutate({ name: column.name, position })}
                    onEdit={() => setEditing(column)}
                    onAskRemove={() => setConfirming(column.name)}
                    onRemove={() => drop.mutate(column.name)}
                    onCancelRemove={() => setConfirming(null)}
                  />
                )
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      <ErrorList messages={[move.error, drop.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {ctx.writable ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setEditing('new')}>
            {t('contratFilesAddColumn')}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => setPasting(true)}>
            {t('contratFilesPasteColumns')}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => setImporting(true)}>
            {t('contratFilesSchemaColumns')}
          </button>
        </div>
      ) : null}
      {editing !== null ? <ColumnDialog ctx={ctx} file={file} column={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
      {pasting ? <PasteColumnsDialog ctx={ctx} file={file} onClose={() => setPasting(false)} /> : null}
      {importing ? <SchemaColumnsDialog ctx={ctx} file={file} onClose={() => setImporting(false)} /> : null}
    </div>
  )
}

function MetadataCell({ items, choices }: { items: ContratColumnMetadata[]; choices: ContratReferenceChoices | undefined }) {
  const { t } = useTranslation()
  if (items.length === 0) return null
  return (
    <ul className="list-plain" aria-label={t('contratFilesMetadata')}>
      {items.map((item) => (
        <li key={`${item.type}-${item.target}-${item.ref}`}>
          <ReferenceLink item={item} choices={choices} />
        </li>
      ))}
    </ul>
  )
}

function ColumnRows({
  ctx,
  column,
  rank,
  last,
  width,
  lists,
  metadata,
  problems,
  canMove,
  confirming,
  removing,
  onMove,
  onEdit,
  onAskRemove,
  onRemove,
  onCancelRemove,
}: {
  ctx: SpecContext
  column: ContratFilesColumn
  rank: number
  last: boolean
  width: number
  lists: Map<string, ContratFilesValueList>
  metadata: ReactNode
  problems: ContratFilesProblem[]
  canMove: boolean
  confirming: boolean
  removing: boolean
  onMove: (position: number) => void
  onEdit: () => void
  onAskRemove: () => void
  onRemove: () => void
  onCancelRemove: () => void
}) {
  const { t } = useTranslation()
  const list = column.list_key ? lists.get(column.list_key) : undefined
  const multiple = column.multiple
  return (
    <>
      <tr
        className={[problems.length > 0 ? 'contrat-files-row-warn' : '', multiple || problems.length > 0 ? 'contrat-files-row-has-sub' : '']
          .filter(Boolean)
          .join(' ') || undefined}
      >
        <td className="contrat-files-num mono">{rank + 1}</td>
        <td className="contrat-files-name">{column.name}</td>
        <td>{typeLabel(t, column.type)}</td>
        <td className="mono">{column.length ?? ''}</td>
        <td className="mono contrat-files-clip" title={column.format}>
          {column.format}
        </td>
        <td>{obligationLabel(t, column.obligation)}</td>
        <td>{column.list_key ? <span title={list?.description || undefined}>{list?.name || column.list_key}</span> : null}</td>
        <td className="mono contrat-files-clip" title={column.example}>
          {column.example}
        </td>
        <td className="contrat-files-clip contrat-files-description" title={column.description}>
          {column.description}
        </td>
        <td>{metadata}</td>
        {ctx.writable ? (
          <td className="contrat-files-actions">
            {confirming ? (
              <ConfirmRemove label={t('contratFilesRemoveConfirm')} busy={removing} onConfirm={onRemove} onCancel={onCancelRemove} />
            ) : (
              <span className="row">
                <IconButton icon="up" label={t('contratFilesMoveUp', { name: column.name })} disabled={!canMove || rank === 0} onClick={() => onMove(rank - 1)} />
                <IconButton icon="down" label={t('contratFilesMoveDown', { name: column.name })} disabled={!canMove || last} onClick={() => onMove(rank + 1)} />
                <IconButton icon="edit" label={t('contratFilesEditColumn', { name: column.name })} onClick={onEdit} />
                <IconButton icon="delete" label={t('contratFilesRemoveColumn', { name: column.name })} onClick={onAskRemove} />
              </span>
            )}
          </td>
        ) : null}
      </tr>
      {multiple ? (
        <tr className="contrat-files-subrow">
          <td />
          <td colSpan={width - 1}>
            <span>{t('contratFilesMultipleSummary', { separator: separatorLabel(t, multiple.separator) })}</span>
            {multiple.pair ? <span> · {t('contratFilesPairsSummary', { pair: multiple.pair })}</span> : null}
            {multiple.keys.length > 0 ? (
              <ul className="contrat-files-keys" aria-label={t('contratFilesCatalogOf', { name: column.name })}>
                {multiple.keys.map((k) => (
                  <li key={k.key}>
                    <span className="mono">{k.key}</span>{' '}
                    <span className="muted">
                      ({[typeLabel(t, k.type), k.format, k.list_key ? (lists.get(k.list_key)?.name ?? k.list_key) : ''].filter(Boolean).join(', ')})
                    </span>
                    {k.description ? <span> — {k.description}</span> : null}
                  </li>
                ))}
              </ul>
            ) : null}
          </td>
        </tr>
      ) : null}
      {problems.length > 0 ? (
        <tr className="contrat-files-subrow">
          <td />
          <td colSpan={width - 1}>
            <ProblemList problems={problems} />
          </td>
        </tr>
      ) : null}
    </>
  )
}

// --- Listes de valeurs ------------------------------------------------------------------

function ListsSection({ ctx }: { ctx: SpecContext }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [editing, setEditing] = useState<ContratFilesValueList | 'new' | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)
  const drop = useMutation({
    mutationFn: (key: string) => api.dropContratFilesList(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, key),
    onSuccess: async (written) => {
      setConfirming(null)
      await apply(written)
    },
  })
  const lists = ctx.spec.spec.lists
  // Où chaque liste sert : les colonnes et les clés de catalogue qui la citent.
  const uses = new Map<string, string[]>()
  for (const file of ctx.spec.spec.files) {
    for (const column of file.columns) {
      const label = `${file.name || file.key} · ${column.name}`
      if (column.list_key) uses.set(column.list_key, [...(uses.get(column.list_key) ?? []), label])
      for (const k of column.multiple?.keys ?? []) {
        if (k.list_key) uses.set(k.list_key, [...(uses.get(k.list_key) ?? []), `${label} · ${k.key}`])
      }
    }
  }
  return (
    <section className="panel stack stack-tight" aria-label={t('contratFilesLists')}>
      <div className="row">
        <h2 className="panel-label">{t('contratFilesLists')}</h2>
        {ctx.writable ? (
          <button type="button" className="btn btn-sm" onClick={() => setEditing('new')}>
            {t('contratFilesAddList')}
          </button>
        ) : null}
      </div>
      {lists.length === 0 ? <p className="muted">{t('contratFilesNoListYet')}</p> : null}
      {lists.map((list, index) => (
        <article key={`${index}-${list.key}`} className="contrat-files-list stack stack-tight" aria-label={list.name || list.key}>
          <div className="row">
            <h3 className="contrat-files-file-title">{list.name || list.key}</h3>
            <span className="pill carto-key">{list.key}</span>
            <span className="muted small">
              {uses.has(list.key) ? `${t('contratFilesListUsedBy')} ${(uses.get(list.key) ?? []).join(', ')}` : t('contratFilesListUnused')}
            </span>
            {ctx.writable ? (
              confirming === list.key ? (
                <ConfirmRemove label={t('contratFilesRemoveConfirm')} busy={drop.isPending} onConfirm={() => drop.mutate(list.key)} onCancel={() => setConfirming(null)} />
              ) : (
                <span className="row">
                  <IconButton icon="edit" label={t('contratFilesEditList', { name: list.name || list.key })} onClick={() => setEditing(list)} />
                  <IconButton icon="delete" label={t('contratFilesRemoveList', { name: list.name || list.key })} onClick={() => setConfirming(list.key)} />
                </span>
              )
            ) : null}
          </div>
          {list.description ? <p className="contrat-files-text">{list.description}</p> : null}
          <ProblemList problems={problemsUnder(ctx.spec.problems, `listes[${index}]`)} />
          {list.values.length === 0 ? (
            <p className="muted small">{t('contratFilesNoValue')}</p>
          ) : (
            <table className="table contrat-files-table contrat-files-values" aria-label={t('contratFilesValuesOf', { name: list.name || list.key })}>
              <thead>
                <tr>
                  <th>{t('contratFilesListValue')}</th>
                  <th>{t('contratFilesListValueDescription')}</th>
                </tr>
              </thead>
              <tbody>
                {list.values.map((v, rank) => (
                  <tr key={`${rank}-${v.value}`}>
                    <td className="mono">{v.value}</td>
                    <td>{v.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </article>
      ))}
      <ErrorList messages={drop.error ? errorMessages(t, drop.error) : []} />
      {editing !== null ? <ListDialog ctx={ctx} list={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
    </section>
  )
}
