import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { CopyButton } from './CopyButton'
import { ErrorList } from './ErrorList'
import { RailMap } from './RailMap'

// L'historique du dépôt en « chemin de fer », avec le détail du commit choisi (Gael,
// 08/12/2026 : « il est temps de finir la partie chemin de fer de la branche. Tu vas
// également la mettre dans Publier avec un bouton voir l'historique. Pour chaque commit
// voir les infos »). Partagé par l'onglet Historique d'un espace et par Publier.

const PAGE = 200

export function useFormatDate() {
  const { i18n } = useTranslation()
  return (iso: string) => {
    const date = new Date(iso)
    return Number.isNaN(date.getTime())
      ? iso
      : new Intl.DateTimeFormat(i18n.resolvedLanguage, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
  }
}

export function BranchHistory({
  spaceId,
  branchId = null,
  selectedVersion = null,
  onSelectVersion,
}: {
  spaceId: string
  // La branche que montre la page, dont les commits non publiés sont dessinés (ticket
  // 37b89b0f) ; sans elle, le serveur prend la branche regardée enregistrée.
  branchId?: string | null
  selectedVersion?: number | null
  onSelectVersion?: (n: number) => void
}) {
  const { t } = useTranslation()
  const formatDate = useFormatDate()
  const [limit, setLimit] = useState(PAGE)
  const [commit, setCommit] = useState<string | null>(null)
  const railmap = useQuery({
    queryKey: ['railmap', spaceId, limit, branchId],
    queryFn: () => api.getRailmap(spaceId, limit, branchId),
    retry: false,
  })
  if (railmap.isLoading) {
    return (
      <div className="combo-busy" role="status">
        <span className="spinner" aria-hidden="true" />
        {t('railmapLoading')}
      </div>
    )
  }
  if (railmap.error) return <ErrorList messages={errorMessages(t, railmap.error)} />
  if (!railmap.data?.lines) return null
  return (
    <div className={`branch-history${commit ? ' has-commit' : ''}`}>
      <div className="branch-history-map">
        <RailMap
          data={railmap.data}
          selected={selectedVersion}
          onSelectVersion={onSelectVersion}
          selectedCommit={commit}
          onSelectCommit={setCommit}
          onLoadOlder={() => setLimit((n) => n + PAGE)}
          formatDate={formatDate}
        />
      </div>
      {commit ? (
        <CommitPanel
          spaceId={spaceId}
          branchId={branchId}
          sha={commit}
          lineOf={(sha) => railmap.data.nodes.find((n) => n.sha === sha)}
          onSelect={setCommit}
          onClose={() => setCommit(null)}
        />
      ) : null}
    </div>
  )
}

const STATUS_KEYS: Record<string, string> = {
  A: 'commitFileAdded',
  M: 'commitFileModified',
  D: 'commitFileDeleted',
  R: 'commitFileRenamed',
  T: 'commitFileModified',
}

function CommitPanel({
  spaceId,
  branchId,
  sha,
  lineOf,
  onSelect,
  onClose,
}: {
  spaceId: string
  branchId: string | null
  sha: string
  lineOf: (sha: string) => { kind: string; number: number | null; label: string | null } | undefined
  onSelect: (sha: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const formatDate = useFormatDate()
  const panel = useRef<HTMLElement>(null)
  const details = useQuery({
    queryKey: ['commit', spaceId, sha, branchId],
    queryFn: () => api.getCommit(spaceId, sha, branchId),
    retry: false,
    staleTime: Infinity,
  })
  useEffect(() => {
    panel.current?.scrollIntoView?.({ block: 'nearest' })
  }, [sha])
  const node = lineOf(sha)
  const d = details.data
  const added = d?.files.reduce((sum, f) => sum + (f.additions ?? 0), 0) ?? 0
  const removed = d?.files.reduce((sum, f) => sum + (f.deletions ?? 0), 0) ?? 0
  return (
    <aside ref={panel} className="commit-panel panel" aria-label={t('commitPanelTitle')}>
      <div className="commit-panel-head">
        <h3 className="commit-panel-title">{d?.subject ?? t('commitPanelTitle')}</h3>
        <button type="button" className="btn btn-sm" aria-label={t('close')} title={t('close')} onClick={onClose}>
          ×
        </button>
      </div>
      {node?.kind === 'version' && node.number !== null ? (
        <p className="commit-panel-badges">
          <span className="railmap-station">
            {t('railStation', { number: node.number, label: node.label ?? '' })}
          </span>
        </p>
      ) : null}
      {node?.kind === 'unpublished' ? <p className="muted small">{t('commitUnpublishedHint')}</p> : null}
      {details.isLoading ? <p className="muted small">{t('loading')}</p> : null}
      <ErrorList messages={details.error ? errorMessages(t, details.error) : []} />
      {d ? (
        <>
          {d.body ? <pre className="commit-panel-body">{d.body}</pre> : null}
          <dl className="commit-panel-facts">
            <dt>{t('commitSha')}</dt>
            <dd>
              <code>{d.sha}</code> <CopyButton text={d.sha} icon />
            </dd>
            <dt>{t('colAuthor')}</dt>
            <dd>
              {d.author} · {formatDate(d.date)}
            </dd>
            {d.committer !== d.author || d.committed !== d.date ? (
              <>
                <dt>{t('commitCommitter')}</dt>
                <dd>
                  {d.committer} · {formatDate(d.committed)}
                </dd>
              </>
            ) : null}
            <dt>{t('commitParents', { count: d.parents.length })}</dt>
            <dd>
              {d.parents.length === 0 ? (
                <span className="muted">{t('commitNoParent')}</span>
              ) : (
                d.parents.map((p) => (
                  <button key={p} type="button" className="btn-link commit-parent" onClick={() => onSelect(p)}>
                    <code>{p.slice(0, 8)}</code>
                  </button>
                ))
              )}
            </dd>
          </dl>
          <h4 className="commit-panel-subtitle">
            {t('commitFiles', { count: d.files_total })}
            {d.files_total > 0 ? (
              <span className="commit-panel-stat">
                {' '}
                <span className="commit-add">+{added}</span> <span className="commit-del">−{removed}</span>
              </span>
            ) : null}
          </h4>
          {d.files.length > 0 ? (
            <ul className="commit-files">
              {d.files.map((f) => (
                <li key={f.path} className="commit-file">
                  <span className={`commit-file-status commit-file-${f.status}`} title={t(STATUS_KEYS[f.status] ?? 'commitFileModified')}>
                    {f.status}
                  </span>
                  <span className="commit-file-path">{f.path}</span>
                  <span className="commit-file-stat">
                    {f.additions === null ? (
                      <span className="muted">{t('commitFileBinary')}</span>
                    ) : (
                      <>
                        <span className="commit-add">+{f.additions}</span> <span className="commit-del">−{f.deletions}</span>
                      </>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          {d.files_total > d.files.length ? (
            <p className="muted small">{t('commitFilesTruncated', { shown: d.files.length, total: d.files_total })}</p>
          ) : null}
        </>
      ) : null}
    </aside>
  )
}
