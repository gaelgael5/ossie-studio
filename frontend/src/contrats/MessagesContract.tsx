import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type {
  ContratDetail,
  ContratFilesProblem,
  ContratMessagesChannel,
  ContratMessagesContent,
  ContratMessagesEnvelope,
  ContratMessagesHeader,
  ContratMessagesMessage,
  ContratMessagesWrite,
} from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { BusyButton } from '../components/BusyButton'
import { CodeViewer } from '../components/CodeViewer'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog, useChangedSinceOpen } from './FilesDialogs'
import { problemsUnder, problemText, useApplyDetail } from './filesSpec'
import { JsonSchemaTree } from './JsonSchemaTree'

// Fiche d'un contrat de messages (MOM, ticket docflow 49e90b62). Gael, 17/12/2026 : des
// contrats « kafka, RabbitMq, mqtt, ... » qui ont « comme pour la partie fichier la
// particularité d'être une enveloppe dans laquelle on passe un payload qui obéit à un
// contrat », et « que l'utilisateur puisse maîtriser la technologie ». Même déroulé que la
// fiche d'un contrat de fichiers (`FilesSpecSections`) : des versions, seule la dernière
// s'écrit ; le corps montre la technologie, puis chaque canal avec son enveloppe et ses
// messages, et le schéma de chaque payload lisible, avec « Copier ». Personne n'écrit de YAML.

type Technology = ContratMessagesContent['technologies'][number]

export function messagesQueryKey(spaceId: string, branchId: string, key: string, version: string) {
  return ['contrat-messages', spaceId, branchId, key, version]
}

/** Après une écriture : la fiche et le contenu rendus remplacent ceux de l'écran. */
function useApplyMessages(spaceId: string, branchId: string, contractKey: string) {
  const queryClient = useQueryClient()
  const applyDetail = useApplyDetail(spaceId, branchId, contractKey)
  return async (written: ContratMessagesWrite) => {
    const { messages, ...detail } = written
    queryClient.setQueryData(messagesQueryKey(spaceId, branchId, contractKey, messages.version), messages)
    await applyDetail(detail)
  }
}

export function technologyLabel(t: TFunction, technology: string): string {
  return t(`contratMessagesTechnologyLabel.${technology}`, {
    defaultValue: technology,
  })
}

export function MessagesSpecSections({
  spaceId,
  branchId,
  contract,
  editable,
  chosen,
  onChoose,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  /** La version demandée par l'adresse (`?version=`) ou choisie dans la liste ; aucune : la dernière. */
  chosen: string | null
  onChoose: (name: string) => void
}) {
  const latest = contract.versions.at(-1)?.name ?? null
  if (latest === null) return <FirstVersion spaceId={spaceId} branchId={branchId} contract={contract} editable={editable} />
  const version = chosen !== null && contract.versions.some((v) => v.name === chosen) ? chosen : latest
  return (
    <>
      <VersionsPanel spaceId={spaceId} branchId={branchId} contract={contract} editable={editable} shown={version} onShow={onChoose} />
      <Content key={version} spaceId={spaceId} branchId={branchId} contract={contract} editable={editable} version={version} />
    </>
  )
}

const TECHNOLOGIES: Technology[] = ['kafka', 'rabbitmq', 'mqtt', 'other']

function TechnologySelect({ value, onChange, label }: { value: string; onChange: (value: Technology) => void; label: string }) {
  const { t } = useTranslation()
  return (
    <select className="input" aria-label={label} value={value} onChange={(e) => onChange(e.target.value as Technology)}>
      {TECHNOLOGIES.map((tech) => (
        <option key={tech} value={tech}>
          {technologyLabel(t, tech)}
        </option>
      ))}
    </select>
  )
}

/** Le contrat n'a encore aucune version : la première se crée avec sa technologie. */
function FirstVersion({ spaceId, branchId, contract, editable }: { spaceId: string; branchId: string; contract: ContratDetail; editable: boolean }) {
  const { t } = useTranslation()
  const apply = useApplyMessages(spaceId, branchId, contract.key)
  const [name, setName] = useState(contract.next_version ?? 'v1')
  const [technology, setTechnology] = useState<Technology>('kafka')
  const create = useMutation({
    mutationFn: () => api.createContratMessagesVersion(spaceId, branchId, contract.key, name.trim(), technology),
    onSuccess: apply,
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratMessagesSpec')}>
      <h2 className="panel-label">{t('contratMessagesSpec')}</h2>
      <p className="muted">{t('contratMessagesNoVersion')}</p>
      {editable ? (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate()
          }}
        >
          <input className="input mono" aria-label={t('contratFilesVersionName')} value={name} onChange={(e) => setName(e.target.value)} />
          <TechnologySelect value={technology} onChange={setTechnology} label={t('contratMessagesTechnology')} />
          <BusyButton type="submit" className="btn btn-primary btn-sm" busy={create.isPending} busyText={t('contratSaving')} disabled={!name.trim()}>
            {t('contratFilesCreateFirstVersion')}
          </BusyButton>
        </form>
      ) : null}
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
    </section>
  )
}

/** Les versions : la dernière s'écrit (note, retrait), les anciennes sont figées. */
function VersionsPanel({
  spaceId,
  branchId,
  contract,
  editable,
  shown,
  onShow,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
  shown: string
  onShow: (name: string) => void
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const apply = useApplyMessages(spaceId, branchId, contract.key)
  const applyDetail = useApplyDetail(spaceId, branchId, contract.key)
  const versions = contract.versions
  const latest = versions[versions.length - 1]
  const previous = versions.length > 1 ? versions[versions.length - 2] : null
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [noting, setNoting] = useState(false)
  const [note, setNote] = useState('')
  const [removing, setRemoving] = useState(false)
  // Une autre version change d'état (figée ou modifiable) : son contenu en cache est relu.
  const refresh = (version: string) =>
    queryClient.resetQueries({
      queryKey: messagesQueryKey(spaceId, branchId, contract.key, version),
      exact: true,
    })
  const create = useMutation({
    mutationFn: () => api.createContratMessagesVersion(spaceId, branchId, contract.key, name.trim()),
    onSuccess: async (written) => {
      await apply(written)
      await refresh(latest.name)
      setCreating(false)
      onShow(written.messages.version)
    },
  })
  const saveNote = useMutation({
    mutationFn: () => api.setContratMessagesVersionNote(spaceId, branchId, contract.key, latest.name, note.trim()),
    onSuccess: async (written) => {
      await apply(written)
      setNoting(false)
    },
  })
  const remove = useMutation({
    mutationFn: () => api.removeContratVersion(spaceId, branchId, contract.key, latest.name),
    onSuccess: async (detail) => {
      await applyDetail(detail)
      queryClient.removeQueries({
        queryKey: messagesQueryKey(spaceId, branchId, contract.key, latest.name),
        exact: true,
      })
      if (previous) await refresh(previous.name)
      setRemoving(false)
      onShow(previous?.name ?? '')
    },
  })
  const current = versions.find((v) => v.name === shown) ?? latest
  return (
    <section className="panel stack stack-tight contrat-files-versions" aria-label={t('contratFilesVersions')}>
      <div className="row contrat-files-versions-head">
        <h2 className="panel-label">{t('contratFilesVersions')}</h2>
        {editable && !creating ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setName(contract.next_version ?? '')
              create.reset()
              setCreating(true)
            }}
          >
            {t('contratFilesNewVersion')}
          </button>
        ) : null}
      </div>
      {creating ? (
        <form
          className="stack stack-tight contrat-files-new-version"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate()
          }}
        >
          <div className="row">
            <input className="input mono" aria-label={t('contratFilesNewVersionName')} value={name} autoFocus onChange={(e) => setName(e.target.value)} />
            <BusyButton type="submit" className="btn btn-primary btn-sm" busy={create.isPending} busyText={t('contratSaving')} disabled={!name.trim()}>
              {t('contratFilesCreateVersion')}
            </BusyButton>
            <button type="button" className="btn btn-sm" onClick={() => setCreating(false)}>
              {t('cancelEdit')}
            </button>
          </div>
          <span className="field-hint">{t('contratMessagesNewVersionHelp', { latest: latest.name })}</span>
          <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        </form>
      ) : null}
      <div className="table-wrap">
        <table className="table contrat-files-table" aria-label={t('contratFilesVersionsTable')}>
          <thead>
            <tr>
              <th>{t('contratFilesVersionCol')}</th>
              <th>{t('contratFilesVersionNote')}</th>
              <th>{t('contratFilesVersionUpdated')}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {[...versions].reverse().map((version) => {
              const isLatest = version.name === latest.name
              const isShown = version.name === current.name
              return (
                <tr key={version.name} className={isShown ? 'is-selected' : undefined} aria-current={isShown ? 'true' : undefined}>
                  <td>
                    <span className="mono">{version.name}</span>{' '}
                    <span className={`pill ${isLatest ? 'contrat-files-latest' : 'contrat-files-frozen'}`}>
                      {t(isLatest ? 'contratFilesVersionLatest' : 'contratFilesVersionFrozen')}
                    </span>
                  </td>
                  <td className="contrat-files-version-note">{version.note || <span className="muted">—</span>}</td>
                  <td className="muted">{version.updated_at ? (formatDateTime(version.updated_at, i18n.language) ?? version.updated_at) : ''}</td>
                  <td className="contrat-files-actions">
                    {isShown ? (
                      <span className="muted small">{t('contratFilesVersionShown')}</span>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={t('contratFilesVersionShowLabel', {
                          name: version.name,
                        })}
                        onClick={() => onShow(version.name)}
                      >
                        {t('contratFilesVersionShow')}
                      </button>
                    )}
                    {isLatest && editable ? (
                      <>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            setNote(latest.note ?? '')
                            saveNote.reset()
                            setNoting(true)
                          }}
                        >
                          {t('contratFilesEditNote')}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          aria-label={t('contratFilesRemoveVersionLabel', {
                            name: version.name,
                          })}
                          onClick={() => {
                            remove.reset()
                            setRemoving(true)
                          }}
                        >
                          {t('contratFilesRemoveVersion')}
                        </button>
                      </>
                    ) : null}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {current.name !== latest.name ? (
        <p className="contrat-files-frozen-note" role="note">
          {t('contratFilesFrozenNote', {
            name: current.name,
            latest: latest.name,
          })}
        </p>
      ) : null}
      {noting ? (
        <Dialog
          title={t('contratFilesNoteTitle', { name: latest.name })}
          busy={saveNote.isPending}
          canSave
          error={saveNote.error}
          onSave={() => saveNote.mutate()}
          onClose={() => setNoting(false)}
        >
          <label className="field">
            <span className="field-label">{t('contratFilesVersionNote')}</span>
            <textarea className="input" rows={5} value={note} autoFocus onChange={(e) => setNote(e.target.value)} />
          </label>
        </Dialog>
      ) : null}
      {removing ? (
        <Dialog
          title={t('contratFilesRemoveTitle', { name: latest.name })}
          busy={remove.isPending}
          canSave
          error={remove.error}
          saveLabel={t('contratFilesRemoveVersionConfirm')}
          onSave={() => remove.mutate()}
          onClose={() => setRemoving(false)}
        >
          <p>{t('contratMessagesRemoveBody', { name: latest.name })}</p>
          <p className="contrat-files-frozen-note" role="alert">
            {previous ? t('contratFilesRemoveReopens', { previous: previous.name }) : t('contratFilesRemoveNoneLeft')}
          </p>
        </Dialog>
      ) : null}
    </section>
  )
}

/** Ce que partagent les sections du contenu : où écrire et ce qui est affiché. */
interface Ctx {
  spaceId: string
  branchId: string
  contractKey: string
  version: string
  content: ContratMessagesContent
  /** Écrire : le droit `contrats:write`, sur une version qui n'est pas figée. */
  writable: boolean
}

function Content({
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
    queryKey: messagesQueryKey(spaceId, branchId, contract.key, version),
    queryFn: () => api.getContratMessages(spaceId, branchId, contract.key, version),
  })
  const content = query.data
  if (!content) {
    return (
      <section className="panel stack stack-tight" aria-label={t('contratMessagesSpec')}>
        <h2 className="panel-label">{t('contratMessagesSpec')}</h2>
        <ErrorList messages={query.error ? errorMessages(t, query.error) : []} />
        {query.isPending ? <p className="muted">{t('loading')}</p> : null}
      </section>
    )
  }
  const ctx: Ctx = {
    spaceId,
    branchId,
    contractKey: contract.key,
    version,
    content,
    writable: editable && !content.frozen,
  }
  return (
    <>
      <TechnologySection ctx={ctx} />
      <ChannelsSection ctx={ctx} />
    </>
  )
}

function Problems({ problems }: { problems: ContratFilesProblem[] }) {
  const { t } = useTranslation()
  if (problems.length === 0) return null
  return (
    <ul className="carto-model-warn">
      {problems.map((p) => (
        <li key={`${p.code}-${p.where}-${p.detail}`}>{problemText(t, p)}</li>
      ))}
    </ul>
  )
}

/** Les champs d'enveloppe renseignés que la technologie `next` ne garde pas. */
export function droppedFields(content: ContratMessagesContent, next: string): string[] {
  const kept = new Set(content.envelope_fields[next] ?? [])
  const out = new Set<string>()
  for (const channel of content.spec.channels) {
    for (const [field, value] of Object.entries(channel.envelope)) {
      const empty = value === undefined || value === '' || value === false || (Array.isArray(value) && value.length === 0)
      if (!empty && !kept.has(field)) out.add(field)
    }
  }
  return [...out]
}

function TechnologySection({ ctx }: { ctx: Ctx }) {
  const { t } = useTranslation()
  const apply = useApplyMessages(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const current = ctx.content.spec.technology
  const [next, setNext] = useState<Technology | null>(null)
  const change = useMutation({
    mutationFn: (technology: string) => api.setContratMessagesTechnology(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, technology),
    onSuccess: async (written) => {
      await apply(written)
      setNext(null)
    },
  })
  const dropped = next ? droppedFields(ctx.content, next) : []
  // Rien à retirer : la technologie change tout de suite ; sinon la fenêtre dit quoi.
  const choose = (technology: Technology) => {
    if (technology === current) return
    if (droppedFields(ctx.content, technology).length === 0) change.mutate(technology)
    else setNext(technology)
  }
  return (
    <section className="panel stack stack-tight" aria-label={t('contratMessagesTechnology')}>
      <h2 className="panel-label">{t('contratMessagesTechnology')}</h2>
      {ctx.writable ? (
        <div className="row">
          <TechnologySelect value={current} onChange={choose} label={t('contratMessagesTechnology')} />
          <span className="field-hint">{t('contratMessagesTechnologyHelp')}</span>
        </div>
      ) : (
        <p>
          <span className="badge">{technologyLabel(t, current)}</span>
        </p>
      )}
      <ErrorList messages={change.error && !next ? errorMessages(t, change.error) : []} />
      <Problems problems={ctx.content.problems.filter((p) => p.where === 'technology' || p.where === 'channels')} />
      {next ? (
        <Dialog
          title={t('contratMessagesTechnologyChangeTitle', {
            technology: technologyLabel(t, next),
          })}
          busy={change.isPending}
          canSave
          error={change.error}
          saveLabel={t('contratMessagesTechnologyChangeConfirm')}
          onSave={() => change.mutate(next)}
          onClose={() => setNext(null)}
        >
          <p>
            {t('contratMessagesTechnologyChangeBody', {
              technology: technologyLabel(t, next),
            })}
          </p>
          <ul>
            {dropped.map((field) => (
              <li key={field}>{t(`contratMessagesField.${field}`, { defaultValue: field })}</li>
            ))}
          </ul>
        </Dialog>
      ) : null}
    </section>
  )
}

function ChannelsSection({ ctx }: { ctx: Ctx }) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState<ContratMessagesChannel | 'new' | null>(null)
  const channels = ctx.content.spec.channels
  return (
    <section className="panel stack stack-tight" aria-label={t('contratMessagesChannels')}>
      <div className="row contrat-files-versions-head">
        <h2 className="panel-label">{t('contratMessagesChannels')}</h2>
        {ctx.writable ? (
          <button type="button" className="btn btn-sm btn-primary" onClick={() => setEditing('new')}>
            {t('contratMessagesNewChannel')}
          </button>
        ) : null}
      </div>
      {channels.length === 0 ? <p className="muted">{t('contratMessagesNoChannel')}</p> : null}
      {channels.map((channel, rank) => (
        <ChannelBlock key={channel.name} ctx={ctx} channel={channel} rank={rank} onEdit={() => setEditing(channel)} />
      ))}
      {editing ? <ChannelDialog ctx={ctx} channel={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
    </section>
  )
}

/** Les champs d'enveloppe montrés, hors en-têtes, dans l'ordre de la technologie. */
function envelopeRows(t: TFunction, ctx: Ctx, envelope: ContratMessagesEnvelope): [string, string][] {
  const fields = (ctx.content.envelope_fields[ctx.content.spec.technology] ?? []).filter((f) => f !== 'headers')
  return fields.map((field) => {
    const value = envelope[field as keyof ContratMessagesEnvelope]
    if (field === 'retain') return [field, t(value ? 'yes' : 'no')]
    if (value === undefined || value === '') return [field, '—']
    return [field, String(value)]
  })
}

function ChannelBlock({ ctx, channel, rank, onEdit }: { ctx: Ctx; channel: ContratMessagesChannel; rank: number; onEdit: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyMessages(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [confirming, setConfirming] = useState(false)
  const [editing, setEditing] = useState<ContratMessagesMessage | 'new' | null>(null)
  const remove = useMutation({
    mutationFn: () => api.deleteContratMessagesChannel(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, channel.name),
    onSuccess: apply,
  })
  const where = `channels[${rank}]`
  const own = problemsUnder(ctx.content.problems, where).filter((p) => !p.where.startsWith(`${where}.messages[`))
  const headers = channel.envelope.headers ?? []
  const hasHeaders = (ctx.content.envelope_fields[ctx.content.spec.technology] ?? []).includes('headers')
  return (
    <article className="panel stack stack-tight contrat-messages-channel" aria-label={t('contratMessagesChannelLabel', { name: channel.name })}>
      <div className="row contrat-files-versions-head">
        <h3 className="mono">{channel.name}</h3>
        {ctx.writable ? (
          <span className="row">
            <button
              type="button"
              className="btn btn-sm"
              aria-label={t('contratMessagesEditChannelLabel', {
                name: channel.name,
              })}
              onClick={onEdit}
            >
              {t('contratMessagesEdit')}
            </button>
            {confirming ? (
              <>
                <BusyButton
                  type="button"
                  className="btn btn-sm btn-danger"
                  busy={remove.isPending}
                  busyText={t('contratSaving')}
                  onClick={() => remove.mutate()}
                >
                  {t('contratMessagesRemoveChannelConfirm')}
                </BusyButton>
                <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                  {t('cancelEdit')}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-sm btn-danger"
                aria-label={t('contratMessagesRemoveChannelLabel', {
                  name: channel.name,
                })}
                onClick={() => setConfirming(true)}
              >
                {t('contratMessagesRemove')}
              </button>
            )}
          </span>
        ) : null}
      </div>
      {channel.description ? <p>{channel.description}</p> : null}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <Problems problems={own} />
      <dl className="contrat-messages-envelope">
        {envelopeRows(t, ctx, channel.envelope).map(([field, value]) => (
          <div key={field} className="row">
            <dt className="muted">{t(`contratMessagesField.${field}`, { defaultValue: field })}</dt>
            <dd className="mono">{value}</dd>
          </div>
        ))}
      </dl>
      {hasHeaders ? (
        headers.length > 0 ? (
          <table className="table" aria-label={t('contratMessagesHeadersOf', { name: channel.name })}>
            <thead>
              <tr>
                <th>{t('contratMessagesHeaderName')}</th>
                <th>{t('contratMessagesHeaderDescription')}</th>
                <th>{t('contratMessagesHeaderRequired')}</th>
              </tr>
            </thead>
            <tbody>
              {headers.map((h) => (
                <tr key={h.name}>
                  <td className="mono">{h.name}</td>
                  <td>{h.description ?? ''}</td>
                  <td>{t(h.required ? 'yes' : 'no')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted small">{t('contratMessagesNoHeader')}</p>
        )
      ) : null}
      <div className="row contrat-files-versions-head">
        <h4>{t('contratMessagesMessages')}</h4>
        {ctx.writable ? (
          <button
            type="button"
            className="btn btn-sm"
            aria-label={t('contratMessagesNewMessageLabel', {
              name: channel.name,
            })}
            onClick={() => setEditing('new')}
          >
            {t('contratMessagesNewMessage')}
          </button>
        ) : null}
      </div>
      {channel.messages.map((message, at) => (
        <MessageBlock key={message.name} ctx={ctx} channel={channel} message={message} where={`${where}.messages[${at}]`} onEdit={() => setEditing(message)} />
      ))}
      {editing ? <MessageDialog ctx={ctx} channel={channel.name} message={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
    </article>
  )
}

function MessageBlock({
  ctx,
  channel,
  message,
  where,
  onEdit,
}: {
  ctx: Ctx
  channel: ContratMessagesChannel
  message: ContratMessagesMessage
  where: string
  onEdit: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyMessages(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [tab, setTab] = useState<'readable' | 'text'>('readable')
  const remove = useMutation({
    mutationFn: () => api.deleteContratMessagesMessage(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, channel.name, message.name),
    onSuccess: apply,
  })
  const schema = message.payload.schema ?? ''
  const readable = message.payload.document !== null && message.payload.document !== undefined
  const showText = !readable || tab === 'text'
  return (
    <div className="stack stack-tight contrat-messages-message" aria-label={t('contratMessagesMessageLabel', { name: message.name })}>
      <div className="row contrat-files-versions-head">
        <strong className="mono">{message.name}</strong>
        <span className="badge">
          {t(`contratMessagesPayloadFormat.${message.payload.format}`, {
            defaultValue: message.payload.format,
          })}
        </span>
        {ctx.writable ? (
          <span className="row">
            <button
              type="button"
              className="btn btn-sm"
              aria-label={t('contratMessagesEditMessageLabel', {
                name: message.name,
              })}
              onClick={onEdit}
            >
              {t('contratMessagesEdit')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-sm btn-danger"
              aria-label={t('contratMessagesRemoveMessageLabel', {
                name: message.name,
              })}
              busy={remove.isPending}
              busyText={t('contratSaving')}
              onClick={() => remove.mutate()}
            >
              {t('contratMessagesRemove')}
            </BusyButton>
          </span>
        ) : null}
      </div>
      {message.description ? <p>{message.description}</p> : null}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <Problems problems={problemsUnder(ctx.content.problems, where)} />
      {schema ? (
        <>
          <div className="row">
            {readable ? (
              <div className="tabs" role="tablist">
                <button type="button" role="tab" aria-selected={!showText} className={`tab${!showText ? ' active' : ''}`} onClick={() => setTab('readable')}>
                  {t('rawContract.tabReadable')}
                </button>
                <button type="button" role="tab" aria-selected={showText} className={`tab${showText ? ' active' : ''}`} onClick={() => setTab('text')}>
                  {t('contratRawText')}
                </button>
              </div>
            ) : null}
            <CopyButton text={schema} button label={t('contratMessagesCopySchema')} />
          </div>
          {showText ? (
            <CodeViewer value={schema} label={`${channel.name} ${message.name}`} maxHeight={420} />
          ) : (
            <JsonSchemaTree document={message.payload.document} />
          )}
        </>
      ) : null}
    </div>
  )
}

/** Les champs saisis d'une enveloppe, dans la fenêtre d'un canal. */
interface EnvelopeDraft {
  topic: string
  key: string
  exchange: string
  exchange_type: string
  routing_key: string
  queue: string
  qos: string
  retain: boolean
  headers: ContratMessagesHeader[]
}

function draftOf(envelope: ContratMessagesEnvelope | undefined): EnvelopeDraft {
  return {
    topic: envelope?.topic ?? '',
    key: envelope?.key ?? '',
    exchange: envelope?.exchange ?? '',
    exchange_type: envelope?.exchange_type ?? '',
    routing_key: envelope?.routing_key ?? '',
    queue: envelope?.queue ?? '',
    qos: envelope?.qos === undefined ? '' : String(envelope.qos),
    retain: envelope?.retain ?? false,
    headers: (envelope?.headers ?? []).map((h) => ({
      ...h,
      description: h.description ?? '',
    })),
  }
}

/** L'enveloppe écrite : seulement les champs de la technologie (le serveur ne garde qu'eux). */
function envelopeOf(draft: EnvelopeDraft, fields: string[]): ContratMessagesEnvelope {
  const out: ContratMessagesEnvelope = {}
  for (const field of fields) {
    if (field === 'qos') {
      if (draft.qos !== '') out.qos = Number(draft.qos)
    } else if (field === 'retain') out.retain = draft.retain
    else if (field === 'headers') out.headers = draft.headers.filter((h) => h.name.trim() || (h.description ?? '').trim())
    else (out as Record<string, string>)[field] = draft[field as 'topic']
  }
  return out
}

function ChannelDialog({ ctx, channel, onClose }: { ctx: Ctx; channel: ContratMessagesChannel | null; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyMessages(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [name, setName] = useState(channel?.name ?? '')
  const [description, setDescription] = useState(channel?.description ?? '')
  const [draft, setDraft] = useState<EnvelopeDraft>(() => draftOf(channel?.envelope))
  const fields = ctx.content.envelope_fields[ctx.content.spec.technology] ?? []
  const save = useMutation({
    mutationFn: () =>
      api.putContratMessagesChannel(
        ctx.spaceId,
        ctx.branchId,
        ctx.contractKey,
        ctx.version,
        {
          name: name.trim(),
          description: description.trim(),
          envelope: envelopeOf(draft, fields),
        },
        channel?.name ?? '',
      ),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const set = (patch: Partial<EnvelopeDraft>) => setDraft((d) => ({ ...d, ...patch }))
  const setHeader = (at: number, patch: Partial<ContratMessagesHeader>) =>
    set({
      headers: draft.headers.map((h, i) => (i === at ? { ...h, ...patch } : h)),
    })
  const text = (field: 'topic' | 'key' | 'exchange' | 'routing_key' | 'queue') => (
    <label className="field" key={field}>
      <span className="field-label">{t(`contratMessagesField.${field}`)}</span>
      <input className="input mono" value={draft[field]} onChange={(e) => set({ [field]: e.target.value })} />
      {field === 'topic' && ctx.content.spec.technology === 'mqtt' ? <span className="field-hint">{t('contratMessagesMqttTopicHelp')}</span> : null}
      {field === 'key' ? <span className="field-hint">{t('contratMessagesKafkaKeyHelp')}</span> : null}
    </label>
  )
  const dirty = useChangedSinceOpen({ name, description, draft })
  return (
    <Dialog
      title={channel ? t('contratMessagesEditChannelTitle', { name: channel.name }) : t('contratMessagesNewChannelTitle')}
      busy={save.isPending}
      canSave={name.trim() !== ''}
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      <label className="field">
        <span className="field-label">{t('contratMessagesChannelName')}</span>
        <input className="input mono" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="field">
        <span className="field-label">{t('contratMessagesDescription')}</span>
        <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <p className="muted small">
        {t('contratMessagesEnvelopeOf', {
          technology: technologyLabel(t, ctx.content.spec.technology),
        })}
      </p>
      {fields.map((field) => {
        if (field === 'topic' || field === 'key' || field === 'exchange' || field === 'routing_key' || field === 'queue') return text(field)
        if (field === 'exchange_type')
          return (
            <label className="field" key={field}>
              <span className="field-label">{t('contratMessagesField.exchange_type')}</span>
              <select className="input" value={draft.exchange_type} onChange={(e) => set({ exchange_type: e.target.value })}>
                <option value="">—</option>
                {ctx.content.exchange_types.map((kind) => (
                  <option key={kind} value={kind}>
                    {kind}
                  </option>
                ))}
              </select>
            </label>
          )
        if (field === 'qos')
          return (
            <label className="field" key={field}>
              <span className="field-label">{t('contratMessagesField.qos')}</span>
              <select className="input" value={draft.qos} onChange={(e) => set({ qos: e.target.value })}>
                <option value="">—</option>
                {ctx.content.qos_levels.map((level) => (
                  <option key={level} value={String(level)}>
                    {t(`contratMessagesQos.${level}`, {
                      defaultValue: String(level),
                    })}
                  </option>
                ))}
              </select>
            </label>
          )
        if (field === 'retain')
          return (
            <label className="row" key={field}>
              <input type="checkbox" checked={draft.retain} onChange={(e) => set({ retain: e.target.checked })} />
              <span>{t('contratMessagesField.retain')}</span>
            </label>
          )
        // Les en-têtes : nom, description, obligatoire.
        return (
          <fieldset className="stack stack-tight" key={field}>
            <legend className="field-label">{t('contratMessagesField.headers')}</legend>
            {draft.headers.map((header, at) => (
              <div className="row" key={at}>
                <input
                  className="input mono"
                  aria-label={t('contratMessagesHeaderNameAt', {
                    rank: at + 1,
                  })}
                  placeholder={t('contratMessagesHeaderName')}
                  value={header.name}
                  onChange={(e) => setHeader(at, { name: e.target.value })}
                />
                <input
                  className="input"
                  aria-label={t('contratMessagesHeaderDescriptionAt', {
                    rank: at + 1,
                  })}
                  placeholder={t('contratMessagesHeaderDescription')}
                  value={header.description ?? ''}
                  onChange={(e) => setHeader(at, { description: e.target.value })}
                />
                <label className="row">
                  <input type="checkbox" checked={header.required} onChange={(e) => setHeader(at, { required: e.target.checked })} />
                  <span>{t('contratMessagesHeaderRequired')}</span>
                </label>
                <button type="button" className="btn btn-sm" onClick={() => set({ headers: draft.headers.filter((_, i) => i !== at) })}>
                  {t('contratMessagesRemove')}
                </button>
              </div>
            ))}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() =>
                set({
                  headers: [...draft.headers, { name: '', description: '', required: false }],
                })
              }
            >
              {t('contratMessagesAddHeader')}
            </button>
          </fieldset>
        )
      })}
    </Dialog>
  )
}

/** Les fichiers de schéma qu'on peut téléverser : leur texte va dans l'éditeur, tel quel,
 * comme s'il avait été collé (critère : téléverser et coller donnent le même résultat). */
const SCHEMA_FILES = '.json,.yaml,.yml'

function MessageDialog({ ctx, channel, message, onClose }: { ctx: Ctx; channel: string; message: ContratMessagesMessage | null; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyMessages(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [name, setName] = useState(message?.name ?? '')
  const [description, setDescription] = useState(message?.description ?? '')
  const [format, setFormat] = useState(message?.payload.format ?? ctx.content.payload_formats[0] ?? 'json-schema')
  const [schema, setSchema] = useState(message?.payload.schema ?? '')
  const [uploaded, setUploaded] = useState('')
  const save = useMutation({
    mutationFn: () =>
      api.putContratMessagesMessage(
        ctx.spaceId,
        ctx.branchId,
        ctx.contractKey,
        ctx.version,
        channel,
        {
          name: name.trim(),
          description: description.trim(),
          payload: { format, schema },
        },
        message?.name ?? '',
      ),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const dirty = useChangedSinceOpen({ name, description, format, schema })
  return (
    <Dialog
      title={message ? t('contratMessagesEditMessageTitle', { name: message.name }) : t('contratMessagesNewMessageTitle', { channel })}
      busy={save.isPending}
      canSave={name.trim() !== ''}
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      className="contrat-messages-message-dialog"
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      <label className="field">
        <span className="field-label">{t('contratMessagesMessageName')}</span>
        <input className="input mono" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="field">
        <span className="field-label">{t('contratMessagesDescription')}</span>
        <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <label className="field">
        <span className="field-label">{t('contratMessagesPayloadFormatLabel')}</span>
        <select className="input" value={format} onChange={(e) => setFormat(e.target.value)}>
          {ctx.content.payload_formats.map((f) => (
            <option key={f} value={f}>
              {t(`contratMessagesPayloadFormat.${f}`, { defaultValue: f })}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span className="field-label">{t('contratMessagesSchema')}</span>
        <textarea className="input mono" rows={14} value={schema} spellCheck={false} onChange={(e) => setSchema(e.target.value)} />
        <span className="field-hint">{t('contratMessagesSchemaHelp')}</span>
      </label>
      <label className="field">
        <span className="field-label">{t('contratMessagesSchemaUpload')}</span>
        <input
          type="file"
          accept={SCHEMA_FILES}
          aria-label={t('contratMessagesSchemaUpload')}
          onChange={async (e) => {
            const file = e.target.files?.[0]
            if (!file) return
            setSchema(await file.text())
            setUploaded(file.name)
            e.target.value = ''
          }}
        />
        {uploaded ? <span className="field-hint">{t('contratMessagesSchemaUploaded', { file: uploaded })}</span> : null}
      </label>
    </Dialog>
  )
}
