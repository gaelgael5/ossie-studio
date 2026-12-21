import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, type MyRemark } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { PageHeader } from '../components/PageHeader'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { MY_REMARKS_KEY } from './inbox'
import { RemarkThread } from './RemarksPanel'

// « Mes remarques » (epic « Remarques », ticket 4) : les remarques où l'on est tagué, tous
// espaces confondus. L'objet visé mène à sa fiche, l'onglet « Remarques » ouvert sur la
// remarque ; la remarque elle-même se lit ici, même si l'objet n'est plus trouvé.

type Filter = 'all' | 'unread' | 'open' | 'resolved'

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'myRemarksFilterAll' },
  { value: 'unread', label: 'myRemarksFilterUnread' },
  { value: 'open', label: 'myRemarksFilterOpen' },
  { value: 'resolved', label: 'myRemarksFilterResolved' },
]

const STATE_LABEL: Record<MyRemark['state'], string> = {
  open: 'remarkStateOpen',
  resolved: 'remarkStateResolved',
  orphan: 'remarkStateOrphan',
}

function kept(filter: Filter, remark: MyRemark): boolean {
  if (filter === 'unread') return remark.unread
  if (filter === 'open') return remark.state !== 'resolved'
  if (filter === 'resolved') return remark.state === 'resolved'
  return true
}

export function MyRemarksPage() {
  const { t, i18n } = useTranslation()
  const [filter, setFilter] = useState<Filter>('all')
  const [opened, setOpened] = useState<MyRemark | null>(null)
  const list = useQuery({ queryKey: [...MY_REMARKS_KEY, 'list'], queryFn: api.myRemarks })
  const all = list.data?.remarks ?? []
  const shown = all.filter((r) => kept(filter, r))
  return (
    <main>
      <PageHeader title={t('myRemarksTitle')} subtitle={t('myRemarksIntro')} />
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      <div className="page-body my-remarks">
        <div className="my-remarks-list">
          <div className="pg-segmented" role="group" aria-label={t('myRemarksFilter')}>
            {FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`pg-seg${filter === f.value ? ' active' : ''}`}
                aria-pressed={filter === f.value}
                onClick={() => setFilter(f.value)}
              >
                {t(f.label)}
              </button>
            ))}
          </div>
          {list.isLoading ? <p className="muted small">{t('loading')}</p> : null}
          {list.isSuccess && shown.length === 0 ? (
            <div className="empty-note">{t(all.length === 0 ? 'myRemarksEmpty' : 'myRemarksNoMatch')}</div>
          ) : null}
          {shown.length > 0 ? (
            <div className="panel table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('myRemarksColObject')}</th>
                    <th>{t('myRemarksColAuthor')}</th>
                    <th>{t('myRemarksColLast')}</th>
                    <th>{t('myRemarksColState')}</th>
                    <th aria-label={t('myRemarksRead')} />
                  </tr>
                </thead>
                <tbody>
                  {shown.map((remark) => (
                    <tr
                      key={remark.id}
                      className={`${remark.unread ? 'my-remark-unread' : ''}${opened?.id === remark.id ? ' selected' : ''}`}
                    >
                      <td>
                        <ObjectCell remark={remark} />
                        <div className="muted small my-remark-text">{remark.text}</div>
                      </td>
                      <td>{remark.author.label}</td>
                      <td>
                        <time dateTime={remark.last_activity_at}>
                          {formatDateTime(remark.last_activity_at, i18n.language) ?? remark.last_activity_at}
                        </time>
                      </td>
                      <td>
                        <span className={`badge my-remark-state-${remark.state}`}>{t(STATE_LABEL[remark.state])}</span>
                        {remark.unread ? <span className="badge my-remark-unread-badge">{t('myRemarksUnread')}</span> : null}
                      </td>
                      <td>
                        <button type="button" className="btn btn-sm" onClick={() => setOpened(remark)}>
                          {t('myRemarksRead')}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
        {opened ? (
          <aside className="panel my-remarks-thread" aria-label={t('remarksConversation')}>
            <RemarkThread
              key={opened.id}
              target={{
                spaceId: opened.space.id,
                branchId: '',
                path: opened.path,
                title: opened.object?.name || opened.path,
                properties: [],
              }}
              id={opened.id}
              propertyLabel={(path) => path}
              onBack={() => setOpened(null)}
              backLabel={t('myRemarksClose')}
            />
          </aside>
        ) : null}
      </div>
    </main>
  )
}

function ObjectCell({ remark }: { remark: MyRemark }) {
  const { t } = useTranslation()
  const name = remark.object?.name || remark.path
  return (
    <>
      {remark.object ? (
        <Link to={remark.object.url} title={t('myRemarksOpenObject', { name })}>
          {name}
        </Link>
      ) : (
        <span title={t('myRemarksObjectGoneHint')}>
          {remark.path} <span className="muted small">({t('myRemarksObjectGone')})</span>
        </span>
      )}
      <div className="muted small">{remark.space.name}</div>
    </>
  )
}
