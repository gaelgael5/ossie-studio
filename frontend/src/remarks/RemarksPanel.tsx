import { type FormEvent, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type RemarkMessage, type RemarkPerson, type RemarkSummary } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { SafeMarkdown } from '../components/SafeMarkdown'
import { UnsavedCloseDialog } from '../referentiels/unsaved'
import { useCompanion } from '../companion/CompanionProvider'
import type { TFunction } from 'i18next'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { useMarkRead } from './inbox'
import { targets } from './marks'
import { type RemarkTarget, remarksKey, useRemarks } from './RemarksProvider'

// Onglet « Remarques » du volet droit (epic « Remarques », ticket 1) : les remarques de
// l'objet regardé que la personne voit, la création d'une remarque sur l'objet ou une de
// ses propriétés, et la conversation de chacune avec sa réponse. Une remarque ne vise
// que le contenu publié : un objet qui ne l'est pas encore n'en reçoit pas.
//
// Ticket 3 : l'auteur ou un destinataire résout une remarque (ou la rouvre), comme dans
// une présentation. Une remarque résolue est repliée sous la liste des ouvertes ; on la
// déplie et on lit sa conversation, où la résolution et la réouverture sont inscrites.

/** Les messages d'une erreur de lecture ou d'envoi ; aucune erreur : rien. */
function failures(t: TFunction, error: unknown): string[] {
  return error ? errorMessages(t, error) : []
}

type View = { kind: 'list' } | { kind: 'new' } | { kind: 'thread'; id: string }

/** Ce qui est en cours de rédaction dans l'onglet (son libellé pour la garde), ou null. */
type OnDraft = (label: string | null) => void

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : une remarque ou
// une réponse en cours de rédaction est perdue par « Annuler », « Retour » ou la fermeture
// du volet. Ces gestes passent par la fenêtre de la garde, sans « Enregistrer et quitter » :
// poser une remarque ou répondre la publie aux destinataires, la garde ne le fait pas à la
// place de la personne.

/** Un geste qui abandonne la rédaction : tout de suite sans rien en cours, sinon la garde. */
function useLeaveDraft(label: string, dirty: boolean, onDraft?: OnDraft) {
  const [pending, setPending] = useState<(() => void) | null>(null)
  useEffect(() => {
    onDraft?.(dirty ? label : null)
  }, [onDraft, dirty, label])
  useEffect(() => () => onDraft?.(null), [onDraft])
  const leave = (go: () => void) => (dirty ? setPending(() => go) : go())
  const dialog = pending ? (
    <UnsavedCloseDialog
      label={label}
      onStay={() => setPending(null)}
      onDiscard={() => {
        setPending(null)
        pending()
      }}
    />
  ) : null
  return { leave, dialog }
}

/** L'icône des remarques : une bulle avec deux lignes de texte, au trait comme le robot du
 * compagnon (`currentColor`). */
export function RemarkIcon({ className = 'topnav-companion-icon' }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" />
      <line x1="7.5" y1="9" x2="16.5" y2="9" />
      <line x1="7.5" y1="12.5" x2="13.5" y2="12.5" />
    </svg>
  )
}

export { remarksKey }

export function RemarksPanel() {
  const { t } = useTranslation()
  const remarks = useRemarks()
  const companion = useCompanion()
  const target = remarks?.target ?? null
  // La rédaction en cours dans l'onglet ; l'abandonner remonte l'onglet (`reset`).
  const [draft, setDraft] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [reset, setReset] = useState(0)
  const close = () => companion?.setOpen(false)
  return (
    <div className="companion-panel remarks-panel">
      <header className="companion-head">
        <span className="companion-avatar companion-avatar-head" aria-hidden="true">
          <RemarkIcon className="companion-avatar-robot" />
        </span>
        <div className="companion-title-block">
          <h2 className="companion-title">{t('remarksTitle')}</h2>
          {target ? <span className="remarks-subtitle">{target.title}</span> : null}
        </div>
        <button
          type="button"
          className="btn btn-sm"
          aria-label={t('remarksClose')}
          title={t('remarksClose')}
          onClick={() => (draft ? setConfirming(true) : close())}
        >
          ×
        </button>
      </header>
      {target ? (
        <TargetRemarks
          // Un clic sur une pastille (ticket 2) ramène à la liste, filtrée.
          key={`${target.spaceId}|${target.branchId}|${target.path}|${remarks?.filter.request ?? 0}|${reset}`}
          target={target}
          property={remarks?.filter.property ?? null}
          onClearFilter={() => remarks?.setFilter(null)}
          onDraft={setDraft}
        />
      ) : (
        <p className="remarks-note">{t('remarksNoTarget')}</p>
      )}
      {confirming && draft ? (
        <UnsavedCloseDialog
          label={draft}
          onStay={() => setConfirming(false)}
          onDiscard={() => {
            setConfirming(false)
            setDraft(null)
            setReset((n) => n + 1)
            close()
          }}
        />
      ) : null}
    </div>
  )
}

function TargetRemarks({
  target,
  property,
  onClearFilter,
  onDraft,
}: {
  target: RemarkTarget
  /** Le filtre posé par la pastille d'une propriété (ticket 2) ; null : toutes. */
  property: string | null
  onClearFilter: () => void
  onDraft: OnDraft
}) {
  const { t } = useTranslation()
  const [view, setView] = useState<View>({ kind: 'list' })
  // Une remarque demandée par l'adresse (lien de « Mes remarques », ticket 4) s'ouvre ici.
  const remarksState = useRemarks()
  const linked = remarksState?.linked ?? null
  const takeLinked = remarksState?.takeLinked
  useEffect(() => {
    const id = linked && takeLinked ? takeLinked(target.spaceId) : null
    if (id) setView({ kind: 'thread', id })
  }, [linked, takeLinked, target.spaceId])
  const published = useQuery({
    queryKey: ['remark-target', target.spaceId, target.branchId, target.path],
    queryFn: () => api.remarkTarget(target.spaceId, target.branchId, target.path),
  })
  const list = useQuery({
    queryKey: remarksKey(target.spaceId, target.path),
    queryFn: () => api.listRemarks(target.spaceId, target.path),
  })
  const propertyLabel = (path: string | null) => (path ? labelOf(target, path) : null)

  if (view.kind === 'new' && published.data?.published) {
    return (
      <NewRemark
        target={target}
        defaults={published.data.recipients}
        property={property !== null && target.properties.some((p) => p.path === property) ? property : ''}
        onCancel={() => setView({ kind: 'list' })}
        onCreated={(id) => setView({ kind: 'thread', id })}
        onDraft={onDraft}
      />
    )
  }
  if (view.kind === 'thread') {
    return (
      <RemarkThread
        target={target}
        id={view.id}
        propertyLabel={propertyLabel}
        onBack={() => setView({ kind: 'list' })}
        onDraft={onDraft}
      />
    )
  }
  const all = list.data?.remarks ?? []
  const items = property === null ? all : all.filter((r) => targets(r, property, true))
  const open = items.filter((r) => !r.resolved_at)
  const resolved = items.filter((r) => r.resolved_at)
  const openThread = (id: string) => setView({ kind: 'thread', id })
  return (
    <div className="remarks-body">
      <div className="remarks-actions">
        {published.data?.published ? (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setView({ kind: 'new' })}>
            {t('remarksNew')}
          </button>
        ) : null}
      </div>
      {property !== null ? (
        <p className="remarks-filter" role="status">
          <span>{t('remarksFilteredOn', { property: propertyLabel(property) })}</span>
          <button type="button" className="btn btn-sm" onClick={onClearFilter}>
            {t('remarksShowAll')}
          </button>
        </p>
      ) : null}
      {published.data && !published.data.published ? <p className="remarks-note">{t('remarksUnpublished')}</p> : null}
      <ErrorList messages={[...failures(t, published.error), ...failures(t, list.error)]} />
      {list.isLoading ? <p className="muted small remarks-note">{t('loading')}</p> : null}
      {list.isSuccess && items.length === 0 && (published.data?.published || property !== null) ? (
        <p className="muted small remarks-note">{t(property !== null ? 'remarksEmptyFiltered' : 'remarksEmpty')}</p>
      ) : null}
      <RemarkCards remarks={open} propertyLabel={propertyLabel} onOpen={openThread} />
      {resolved.length > 0 ? (
        <details className="remarks-resolved">
          <summary>{t('remarksResolvedSection', { count: resolved.length })}</summary>
          <p className="muted small remarks-note">{t('remarksResolvedPurge')}</p>
          <RemarkCards remarks={resolved} propertyLabel={propertyLabel} onOpen={openThread} />
        </details>
      ) : null}
    </div>
  )
}

/** Le nom d'une propriété visée : celui de la cible ; pour une propriété imbriquée, celui
 * de la propriété qui la contient suivi du reste du chemin (« Adresse › ville », ticket 2). */
function labelOf(target: RemarkTarget, path: string): string {
  const exact = target.properties.find((p) => p.path === path)
  if (exact) return exact.label
  const parent = target.properties
    .filter((p) => path.startsWith(`${p.path}.`))
    .sort((a, b) => b.path.length - a.path.length)[0]
  return parent ? [parent.label, ...path.slice(parent.path.length + 1).split('.')].join(' › ') : path
}

function RemarkCards({
  remarks,
  propertyLabel,
  onOpen,
}: {
  remarks: RemarkSummary[]
  propertyLabel: (path: string | null) => string | null
  onOpen: (id: string) => void
}) {
  const { t } = useTranslation()
  if (remarks.length === 0) return null
  return (
    <ul className="remarks-list">
      {remarks.map((remark) => (
        <li key={remark.id}>
          <button type="button" className="remark-card" onClick={() => onOpen(remark.id)}>
            <RemarkHead remark={remark} propertyLabel={propertyLabel(remark.property_path)} />
            <span className="remark-card-text">{remark.text}</span>
            {remark.message_count > 1 ? (
              <span className="muted small">{t('remarksReplies', { count: remark.message_count - 1 })}</span>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  )
}

function RemarkHead({ remark, propertyLabel }: { remark: RemarkSummary; propertyLabel: string | null }) {
  const { t, i18n } = useTranslation()
  return (
    <span className="remark-head">
      <strong>{remark.author.label}</strong>
      <span className="muted small">{formatDateTime(remark.created_at, i18n.language) ?? remark.created_at}</span>
      <span className={`badge remark-visibility remark-visibility-${remark.visibility}`}>
        {t(remark.visibility === 'private' ? 'remarksPrivate' : 'remarksPublic')}
      </span>
      {remark.resolved_at ? <span className="badge remark-resolved">{t('remarksResolvedBadge')}</span> : null}
      {!remark.resolved_at && remark.orphaned_at ? (
        <span className="badge remark-orphan" title={t('remarksOrphanHint')}>
          {t('remarkStateOrphan')}
        </span>
      ) : null}
      {propertyLabel ? (
        <span className="badge remark-property" title={t('remarksPropertyHint')}>
          {t('remarksOnProperty', { property: propertyLabel })}
        </span>
      ) : null}
    </span>
  )
}

function NewRemark({
  target,
  defaults,
  property: initialProperty,
  onCancel,
  onCreated,
  onDraft,
}: {
  target: RemarkTarget
  defaults: RemarkPerson[]
  /** La propriété proposée : celle du filtre de l'onglet ; '' : l'objet entier. */
  property: string
  onCancel: () => void
  onCreated: (id: string) => void
  onDraft?: OnDraft
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [property, setProperty] = useState(initialProperty)
  const [visibility, setVisibility] = useState<'public' | 'private'>('public')
  const [recipients, setRecipients] = useState<RemarkPerson[]>(defaults)
  const [search, setSearch] = useState('')
  const [text, setText] = useState('')
  const people = useQuery({
    queryKey: ['remark-people', target.spaceId, target.path, search.trim()],
    queryFn: () => api.remarkPeople(target.spaceId, target.path, search.trim()),
    enabled: search.trim().length > 0,
  })
  const create = useMutation({
    mutationFn: () =>
      api.createRemark(target.spaceId, {
        branch_id: target.branchId,
        path: target.path,
        property_path: property || null,
        visibility,
        text,
        recipients: recipients.map((r) => r.id),
      }),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: remarksKey(target.spaceId, target.path) })
      queryClient.setQueryData(['remark', target.spaceId, created.id], created)
      onCreated(created.id)
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    create.mutate()
  }
  // En cours : le texte, ou un choix qui diffère de ce qui était proposé.
  const dirty =
    text.trim() !== '' ||
    property !== initialProperty ||
    visibility !== 'public' ||
    recipients.map((r) => r.id).join('\u0000') !== defaults.map((r) => r.id).join('\u0000')
  const { leave, dialog } = useLeaveDraft(t('remarksNew'), dirty, onDraft)
  const picked = new Set(recipients.map((r) => r.id))
  const choices = (people.data?.people ?? []).filter((p) => !picked.has(p.id))
  return (
    <form className="remarks-body remarks-form" onSubmit={submit} aria-label={t('remarksNew')}>
      <label className="field">
        <span>{t('remarksTargetLabel')}</span>
        <select className="select" value={property} onChange={(e) => setProperty(e.target.value)}>
          <option value="">{t('remarksWholeObject')}</option>
          {target.properties.map((p) => (
            <option key={p.path} value={p.path}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="remarks-visibility">
        <legend>{t('remarksVisibility')}</legend>
        <label>
          <input type="radio" name="remark-visibility" checked={visibility === 'public'} onChange={() => setVisibility('public')} />{' '}
          {t('remarksPublic')} <span className="muted small">{t('remarksPublicHint')}</span>
        </label>
        <label>
          <input type="radio" name="remark-visibility" checked={visibility === 'private'} onChange={() => setVisibility('private')} />{' '}
          {t('remarksPrivate')} <span className="muted small">{t('remarksPrivateHint')}</span>
        </label>
      </fieldset>
      <div className="field">
        <span id="remark-recipients-label">{t('remarksRecipients')}</span>
        <ul className="remark-recipients" aria-labelledby="remark-recipients-label">
          {recipients.map((r) => (
            <li key={r.id} className="remark-chip">
              <span title={r.email}>{r.label}</span>
              <button
                type="button"
                className="remark-chip-remove"
                aria-label={t('remarksRemoveRecipient', { name: r.label })}
                onClick={() => setRecipients((list) => list.filter((x) => x.id !== r.id))}
              >
                ×
              </button>
            </li>
          ))}
          {recipients.length === 0 ? <li className="muted small">{t('remarksNoRecipient')}</li> : null}
        </ul>
        <input
          className="input"
          type="search"
          value={search}
          placeholder={t('remarksSearchPeople')}
          aria-label={t('remarksSearchPeople')}
          onChange={(e) => setSearch(e.target.value)}
        />
        {search.trim() && people.isSuccess ? (
          <ul className="remark-people" aria-label={t('remarksPeopleFound')}>
            {choices.map((p) => (
              <li key={p.id}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setRecipients((list) => [...list, p])
                    setSearch('')
                  }}
                >
                  {p.label} <span className="muted small">{p.email}</span>
                </button>
              </li>
            ))}
            {choices.length === 0 ? <li className="muted small">{t('remarksNoPeople')}</li> : null}
          </ul>
        ) : null}
      </div>
      <label className="field">
        <span>{t('remarksText')}</span>
        <textarea className="textarea" rows={5} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <ErrorList messages={failures(t, create.error)} />
      <div className="remarks-actions">
        <BusyButton
          type="submit"
          className="btn btn-primary btn-sm"
          busy={create.isPending}
          busyText={t('remarksPosting')}
          disabled={!text.trim()}
        >
          {t('remarksPost')}
        </BusyButton>
        <button type="button" className="btn btn-sm" onClick={() => leave(onCancel)}>
          {t('cancel')}
        </button>
      </div>
      {dialog}
    </form>
  )
}

// Le texte d'un message système de la conversation, selon ce qu'il dit.
export const SYSTEM_MESSAGE: Record<Exclude<RemarkMessage['kind'], 'message'>, string> = {
  resolved: 'remarksResolvedBy',
  reopened: 'remarksReopenedBy',
  object_deleted: 'remarksObjectDeleted',
  property_deleted: 'remarksPropertyDeleted',
}

export function RemarkThread({
  target,
  id,
  propertyLabel,
  onBack,
  backLabel,
  onDraft,
}: {
  target: RemarkTarget
  id: string
  propertyLabel: (path: string | null) => string | null
  onBack: () => void
  /** Le libellé du bouton de retour ; par défaut, le retour à la liste de l'onglet. */
  backLabel?: string
  onDraft?: OnDraft
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [text, setText] = useState('')
  const remark = useQuery({
    queryKey: ['remark', target.spaceId, id],
    queryFn: () => api.getRemark(target.spaceId, id),
  })
  const reply = useMutation({
    mutationFn: () => api.replyToRemark(target.spaceId, id, text),
    onSuccess: async () => {
      setText('')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['remark', target.spaceId, id] }),
        queryClient.invalidateQueries({ queryKey: remarksKey(target.spaceId, target.path) }),
      ])
    },
  })
  const resolve = useMutation({
    mutationFn: (resolved: boolean) => api.setRemarkResolved(target.spaceId, id, resolved),
    onSuccess: async (updated) => {
      queryClient.setQueryData(['remark', target.spaceId, id], updated)
      await queryClient.invalidateQueries({ queryKey: remarksKey(target.spaceId, target.path) })
    },
  })
  // Une autre remarque ouverte : la saisie en cours ne la suit pas.
  useEffect(() => {
    setText('')
  }, [id])
  useMarkRead(target.spaceId, id, remark.dataUpdatedAt)
  const { leave, dialog } = useLeaveDraft(t('remarksReplyLabel'), text.trim() !== '', onDraft)
  const data = remark.data
  return (
    <div className="remarks-body">
      <div className="remarks-actions">
        <button type="button" className="btn btn-sm" onClick={() => leave(onBack)}>
          {backLabel ?? t('remarksBack')}
        </button>
      </div>
      {dialog}
      <ErrorList messages={failures(t, remark.error)} />
      {data ? (
        <>
          <RemarkHead remark={data} propertyLabel={propertyLabel(data.property_path)} />
          {data.can_resolve ? (
            <div className="remarks-actions">
              <BusyButton
                type="button"
                className="btn btn-sm"
                busy={resolve.isPending}
                busyText={t('remarksResolving')}
                onClick={() => resolve.mutate(!data.resolved_at)}
              >
                {t(data.resolved_at ? 'remarksReopen' : 'remarksResolve')}
              </BusyButton>
            </div>
          ) : null}
          <ErrorList messages={failures(t, resolve.error)} />
          {data.recipients.length > 0 ? (
            <p className="muted small">
              {t('remarksRecipientsList', { names: data.recipients.map((r) => r.label).join(', ') })}
            </p>
          ) : null}
          <ol className="remark-messages" aria-label={t('remarksConversation')}>
            {data.messages.map((m) =>
              m.kind !== 'message' ? (
                <li key={m.id} className="remark-message remark-message-system">
                  <time className="muted small" dateTime={m.created_at}>
                    {t(SYSTEM_MESSAGE[m.kind], {
                      name: m.author.label,
                      date: formatDateTime(m.created_at, i18n.language) ?? m.created_at,
                    })}
                  </time>
                </li>
              ) : (
                <li key={m.id} className="remark-message">
                  <div className="remark-message-head">
                    <strong>{m.author.label}</strong>
                    {m.by_agent ? (
                      <span className="badge">
                        {m.agent_label ? t('remarksByNamedAgent', { agent: m.agent_label }) : t('remarksByAgent')}
                      </span>
                    ) : null}
                    <time className="muted small" dateTime={m.created_at}>
                      {formatDateTime(m.created_at, i18n.language) ?? m.created_at}
                    </time>
                  </div>
                  <SafeMarkdown markdown={m.body} />
                </li>
              ),
            )}
          </ol>
          <form
            className="remarks-form"
            onSubmit={(e) => {
              e.preventDefault()
              if (text.trim()) reply.mutate()
            }}
          >
            <label className="field">
              <span>{t('remarksReplyLabel')}</span>
              <textarea className="textarea" rows={3} value={text} onChange={(e) => setText(e.target.value)} />
            </label>
            <ErrorList messages={failures(t, reply.error)} />
            <div className="remarks-actions">
              <BusyButton
                type="submit"
                className="btn btn-primary btn-sm"
                busy={reply.isPending}
                busyText={t('remarksPosting')}
                disabled={!text.trim()}
              >
                {t('remarksReply')}
              </BusyButton>
            </div>
          </form>
        </>
      ) : remark.isLoading ? (
        <p className="muted small">{t('loading')}</p>
      ) : null}
    </div>
  )
}
