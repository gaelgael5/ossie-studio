import { Fragment, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CompanionJournalEvent, CompanionJournalFilter } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'

// Journal des échanges avec le compagnon (Gael, 08/12/2026 : « je voudrais m'assurer que
// tu traces tous les appels et logs tous les échanges. Ça permettra d'améliorer
// l'agent. »). Administrateurs seulement. Un tour par ligne ; un clic l'ouvre en dessous
// avec tout ce qui s'y est passé. L'export rend les tours filtrés, complets, en JSON.

function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`
}

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2)
}

export function CompanionJournalPage() {
  const { t, i18n } = useTranslation()
  const [draft, setDraft] = useState<CompanionJournalFilter>({})
  const [filter, setFilter] = useState<CompanionJournalFilter>({})
  const [pages, setPages] = useState(1)
  const [opened, setOpened] = useState<string | null>(null)
  const turns = useQuery({
    queryKey: ['companion-journal', filter, pages],
    // Les pages se suivent : la liste montrée est la concaténation des `pages` premières.
    queryFn: async () => {
      const all = await Promise.all(
        Array.from({ length: pages }, (_, i) => api.listCompanionJournal(filter, i * 50)),
      )
      return { turns: all.flatMap((p) => p.turns), total: all[0]?.total ?? 0 }
    },
  })
  const exporting = useMutation({
    mutationFn: () => api.exportCompanionJournal(filter),
    onSuccess: (data) => {
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `journal-compagnon-${new Date().toISOString().slice(0, 10)}.json`
      link.click()
      URL.revokeObjectURL(url)
    },
  })
  const when = (iso: string) => new Date(iso).toLocaleString(i18n.language)
  const list = turns.data?.turns ?? []
  return (
    <PageMain>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('companionJournalTitle')}
        subtitle={t('companionJournalIntro')}
        actions={
          <BusyButton
            type="button"
            className="btn"
            busy={exporting.isPending}
            busyText={t('companionJournalExportBusy')}
            onClick={() => exporting.mutate()}
          >
            {t('companionJournalExport')}
          </BusyButton>
        }
      />
      <ErrorList
        messages={[turns.error, exporting.error].flatMap((e) => (e ? errorMessages(t, e) : []))}
      />
      <div className="page-body stack">
        <form
          className="row companion-journal-filters"
          onSubmit={(e) => {
            e.preventDefault()
            setPages(1)
            setOpened(null)
            setFilter(draft)
          }}
        >
          <input
            className="input"
            aria-label={t('companionJournalEmail')}
            placeholder={t('companionJournalEmail')}
            value={draft.email ?? ''}
            onChange={(e) => setDraft({ ...draft, email: e.target.value })}
          />
          <input
            className="input"
            aria-label={t('companionJournalText')}
            placeholder={t('companionJournalText')}
            value={draft.text ?? ''}
            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
          />
          <label className="row">
            <input
              type="checkbox"
              checked={draft.errors ?? false}
              onChange={(e) => setDraft({ ...draft, errors: e.target.checked })}
            />
            {t('companionJournalErrors')}
          </label>
          <button type="submit" className="btn btn-primary">
            {t('companionJournalSearch')}
          </button>
        </form>
        {turns.isSuccess && list.length === 0 ? <div className="empty-note">{t('companionJournalEmpty')}</div> : null}
        {list.length > 0 ? (
          <>
            <p className="muted small">{t('companionJournalTotal', { count: turns.data?.total ?? 0 })}</p>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('companionJournalColWhen')}</th>
                  <th>{t('companionJournalColWho')}</th>
                  <th>{t('companionJournalColMessage')}</th>
                  <th>{t('companionJournalColTools')}</th>
                  <th>{t('companionJournalColErrors')}</th>
                  <th>{t('companionJournalColDuration')}</th>
                </tr>
              </thead>
              <tbody>
                {list.map((turn) => (
                  <Fragment key={turn.turn_id}>
                    <tr
                      className="row-clickable"
                      aria-expanded={opened === turn.turn_id}
                      onClick={() => setOpened(opened === turn.turn_id ? null : turn.turn_id)}
                    >
                      <td className="nowrap">{when(turn.started_at)}</td>
                      <td>
                        {turn.email}
                        {turn.account_deleted ? (
                          <>
                            {' '}
                            <span className="badge badge-muted">{t('companionJournalAccountDeleted')}</span>
                          </>
                        ) : null}
                      </td>
                      <td className="companion-journal-message">{turn.message}</td>
                      <td>{turn.tool_calls}</td>
                      <td className={turn.errors > 0 ? 'text-danger' : ''}>{turn.errors}</td>
                      <td className="nowrap">
                        {turn.answered ? duration(turn.duration_ms) : t('companionJournalNoAnswer')}
                      </td>
                    </tr>
                    {opened === turn.turn_id ? (
                      <tr>
                        <td colSpan={6}>
                          <TurnDetail turnId={turn.turn_id} />
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                ))}
              </tbody>
            </table>
            {list.length < (turns.data?.total ?? 0) ? (
              <button type="button" className="btn" onClick={() => setPages(pages + 1)}>
                {t('companionJournalMore')}
              </button>
            ) : null}
          </>
        ) : null}
      </div>
    </PageMain>
  )
}

function TurnDetail({ turnId }: { turnId: string }) {
  const { t } = useTranslation()
  const turn = useQuery({
    queryKey: ['companion-journal-turn', turnId],
    queryFn: () => api.getCompanionJournalTurn(turnId),
  })
  if (turn.error) return <ErrorList messages={errorMessages(t, turn.error)} />
  if (!turn.data) return <span className="spinner" aria-hidden="true" />
  return (
    <ol className="companion-journal-events" aria-label={t('companionJournalTitle')}>
      {turn.data.events.map((event, i) => (
        <li key={i} className={`companion-journal-event companion-journal-${event.kind}`}>
          <EventView event={event} />
        </li>
      ))}
    </ol>
  )
}

function EventView({ event }: { event: CompanionJournalEvent }) {
  const { t } = useTranslation()
  if (event.kind === 'user') {
    return (
      <div className="stack stack-tight">
        <strong>{t('companionJournalUser')}</strong>
        <pre className="companion-journal-pre">{event.content}</pre>
        {event.attachments && event.attachments.length > 0 ? (
          <span className="muted small">{event.attachments.map((a) => a.name).join(', ')}</span>
        ) : null}
        {event.context ? (
          <details>
            <summary>{t('companionJournalContext')}</summary>
            <pre className="companion-journal-pre">{pretty(event.context)}</pre>
          </details>
        ) : null}
        {event.prompt ? (
          <details>
            <summary>{t('companionJournalPrompt')}</summary>
            <pre className="companion-journal-pre">{event.prompt}</pre>
          </details>
        ) : null}
      </div>
    )
  }
  if (event.kind === 'tool') {
    return (
      <div className="stack stack-tight">
        <span className="row">
          <strong className="mono">{t('companionJournalTool', { tool: event.tool })}</strong>
          <span className={event.outcome === 'ok' ? 'badge' : 'badge badge-danger'}>{event.outcome}</span>
          <span className="muted small">{duration(event.duration_ms)}</span>
        </span>
        <details>
          <summary>{t('companionJournalArguments')}</summary>
          <pre className="companion-journal-pre">{pretty(event.arguments ?? {})}</pre>
        </details>
        <details>
          <summary>{t('companionJournalResult')}</summary>
          <pre className="companion-journal-pre">{event.result}</pre>
        </details>
      </div>
    )
  }
  return (
    <div className="stack stack-tight">
      <span className="row">
        <strong>{t('companionJournalAnswer')}</strong>
        <span className="muted small">{duration(event.duration_ms)}</span>
      </span>
      {event.error ? <span className="text-danger">{t('companionJournalError', { code: event.error })}</span> : null}
      {event.content ? <pre className="companion-journal-pre">{event.content}</pre> : null}
    </div>
  )
}
