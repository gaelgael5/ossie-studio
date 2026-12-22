import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type AdminRemark } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { SafeMarkdown } from '../components/SafeMarkdown'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { SYSTEM_MESSAGE } from './RemarksPanel'

// « Remarques des espaces » dans « Réglages » (epic « Remarques », ticket 5 ; décisions de
// Gael du 22/12/2026) : qui administre un espace voit toutes ses remarques, privées et
// orphelines comprises, lit leur conversation et peut les résoudre. Les droits sont ceux du
// serveur (`spaces:admin` sur l'espace) : la liste des espaces ne propose que ceux-là.

type State = 'all' | 'open' | 'orphan' | 'resolved'

const STATES: { value: State; label: string }[] = [
  { value: 'all', label: 'myRemarksFilterAll' },
  { value: 'open', label: 'myRemarksFilterOpen' },
  { value: 'orphan', label: 'spaceRemarksFilterOrphan' },
  { value: 'resolved', label: 'myRemarksFilterResolved' },
]

const STATE_LABEL: Record<AdminRemark['state'], string> = {
  open: 'remarkStateOpen',
  resolved: 'remarkStateResolved',
  orphan: 'remarkStateOrphan',
}

const adminKey = (spaceId: string) => ['remarks-admin', spaceId]

export function SpaceRemarksSection() {
  const { t, i18n } = useTranslation()
  const spaces = useQuery({ queryKey: ['spaces'], queryFn: api.listSpaces })
  const administered = (spaces.data?.spaces ?? []).filter((s) => s.my_rights?.includes('spaces:admin'))
  const [chosen, setChosen] = useState('')
  const spaceId = chosen || administered[0]?.id || ''
  const [state, setState] = useState<State>('all')
  const [opened, setOpened] = useState<string | null>(null)
  const list = useQuery({
    queryKey: [...adminKey(spaceId), state],
    queryFn: () => api.spaceRemarks(spaceId, state),
    enabled: spaceId !== '',
  })
  const remarks = list.data?.remarks ?? []
  return (
    <section className="stack" aria-label={t('navSpaceRemarks')}>
      <p className="muted small">{t('spaceRemarksIntro')}</p>
      <ErrorList messages={[spaces.error, list.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {spaces.isSuccess && administered.length === 0 ? (
        <div className="empty-note">{t('spaceRemarksNoSpace')}</div>
      ) : null}
      {administered.length > 0 ? (
        <div className="row wrap">
          <label className="field">
            <span>{t('spaceRemarksSpace')}</span>
            <select
              className="select"
              value={spaceId}
              onChange={(e) => {
                setChosen(e.target.value)
                setOpened(null)
              }}
            >
              {administered.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <div className="pg-segmented" role="group" aria-label={t('myRemarksFilter')}>
            {STATES.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`pg-seg${state === f.value ? ' active' : ''}`}
                aria-pressed={state === f.value}
                onClick={() => setState(f.value)}
              >
                {t(f.label)}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      {list.isLoading ? <p className="muted small">{t('loading')}</p> : null}
      {list.isSuccess && remarks.length === 0 ? <div className="empty-note">{t('myRemarksNoMatch')}</div> : null}
      {list.data?.truncated ? <p className="muted small">{t('spaceRemarksTruncated', { count: remarks.length })}</p> : null}
      {remarks.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('myRemarksColObject')}</th>
                <th>{t('myRemarksColAuthor')}</th>
                <th>{t('remarksVisibility')}</th>
                <th>{t('myRemarksColLast')}</th>
                <th>{t('myRemarksColState')}</th>
                <th aria-label={t('myRemarksRead')} />
              </tr>
            </thead>
            <tbody>
              {remarks.map((remark) => (
                <RemarkRow
                  key={remark.id}
                  spaceId={spaceId}
                  remark={remark}
                  opened={opened === remark.id}
                  onToggle={() => setOpened(opened === remark.id ? null : remark.id)}
                  language={i18n.language}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  )
}

function RemarkRow({
  spaceId,
  remark,
  opened,
  onToggle,
  language,
}: {
  spaceId: string
  remark: AdminRemark
  opened: boolean
  onToggle: () => void
  language: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const resolve = useMutation({
    mutationFn: () => api.resolveSpaceRemark(spaceId, remark.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: adminKey(spaceId) }),
  })
  return (
    <>
      <tr className={opened ? 'selected' : undefined}>
        <td>
          <code>{remark.path}</code>
          {remark.property_path ? (
            <div className="muted small">{t('remarksOnProperty', { property: remark.property_path })}</div>
          ) : null}
          <div className="muted small my-remark-text">{remark.text}</div>
        </td>
        <td>{remark.author.label}</td>
        <td>{t(remark.visibility === 'private' ? 'remarksPrivate' : 'remarksPublic')}</td>
        <td>
          <time dateTime={remark.last_activity_at}>
            {formatDateTime(remark.last_activity_at, language) ?? remark.last_activity_at}
          </time>
        </td>
        <td>
          <span className={`badge my-remark-state-${remark.state}`}>{t(STATE_LABEL[remark.state])}</span>
        </td>
        <td>
          <div className="row">
            <button type="button" className="btn btn-sm" aria-expanded={opened} onClick={onToggle}>
              {t(opened ? 'myRemarksClose' : 'myRemarksRead')}
            </button>
            {remark.state !== 'resolved' ? (
              <BusyButton
                type="button"
                className="btn btn-sm"
                busy={resolve.isPending}
                busyText={t('remarksResolving')}
                onClick={() => resolve.mutate()}
              >
                {t('remarksResolve')}
              </BusyButton>
            ) : null}
          </div>
          <ErrorList messages={resolve.error ? errorMessages(t, resolve.error) : []} />
        </td>
      </tr>
      {opened ? (
        <tr>
          <td colSpan={6}>
            <Conversation spaceId={spaceId} remarkId={remark.id} language={language} />
          </td>
        </tr>
      ) : null}
    </>
  )
}

function Conversation({ spaceId, remarkId, language }: { spaceId: string; remarkId: string; language: string }) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: [...adminKey(spaceId), 'detail', remarkId],
    queryFn: () => api.spaceRemark(spaceId, remarkId),
  })
  if (detail.error) return <ErrorList messages={errorMessages(t, detail.error)} />
  if (!detail.data) return <p className="muted small">{t('loading')}</p>
  const recipients = detail.data.recipients.map((p) => p.label).join(', ')
  return (
    <div className="stack" aria-label={t('remarksConversation')}>
      {recipients ? <p className="muted small">{t('remarksRecipientsList', { names: recipients })}</p> : null}
      <ol className="remark-messages">
        {detail.data.messages.map((m) =>
          m.kind !== 'message' ? (
            <li key={m.id} className="remark-message remark-message-system">
              <time className="muted small" dateTime={m.created_at}>
                {t(SYSTEM_MESSAGE[m.kind], { name: m.author.label, date: formatDateTime(m.created_at, language) ?? m.created_at })}
              </time>
            </li>
          ) : (
            <li key={m.id} className="remark-message">
              <div className="remark-message-head">
                <strong>{m.author.label}</strong>
                <time className="muted small" dateTime={m.created_at}>
                  {formatDateTime(m.created_at, language) ?? m.created_at}
                </time>
              </div>
              <SafeMarkdown markdown={m.body} />
            </li>
          ),
        )}
      </ol>
    </div>
  )
}
