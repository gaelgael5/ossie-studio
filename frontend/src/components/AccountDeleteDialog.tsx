import { useState } from 'react'
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import type { DepartureItem, UserItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { IconButton } from './IconButton'

// Supprimer un compte (ticket 5f912462). Décisions de Gael : on supprime, on ne désactive
// pas (18/12/2026) ; seul l'administrateur de l'instance le fait (19/12/2026). La fenêtre
// montre d'abord ce que la personne laisse. Son travail non publié (brouillons, mises de
// côté, publications en attente) va à un successeur. Un conflit apparaît quand le
// successeur a déjà, sur la même branche, un travail du même genre : il n'est jamais
// tranché sans une case cochée ici. Ses connexions et secrets personnels partent avec elle.
// Le dernier administrateur d'un espace ne part pas tant qu'un autre n'est pas nommé.

const key = (item: DepartureItem) => `${item.kind}:${item.branch_id}`

export function AccountDeleteDialog({
  user,
  onClose,
  onDeleted,
}: {
  user: UserItem
  onClose: () => void
  onDeleted: () => void | Promise<void>
}) {
  const { t } = useTranslation()
  const name = user.display_name || user.email
  const [successorId, setSuccessorId] = useState('')
  const [search, setSearch] = useState('')
  const [abandoned, setAbandoned] = useState<Set<string>>(() => new Set())
  const report = useQuery({
    queryKey: ['user-departure', user.id, successorId],
    queryFn: () => api.userDeparture(user.id, successorId),
    // Le bilan d'avant reste affiché pendant qu'on relit celui du nouveau successeur.
    placeholderData: keepPreviousData,
  })
  const candidates = useQuery({
    queryKey: ['users', 'successor', search],
    queryFn: () => api.searchUsers(search, '', '', 20, 0),
    placeholderData: keepPreviousData,
  })
  const remove = useMutation({
    mutationFn: () =>
      api.deleteUserAccount(user.id, {
        successor_id: successorId,
        abandon: conflicts
          .filter((item) => abandoned.has(key(item)))
          .map((item) => ({ kind: item.kind, branch_id: item.branch_id })),
      }),
    onSuccess: async () => {
      await onDeleted()
      onClose()
    },
    // Un refus (conflit apparu, dernier administrateur) : le bilan est relu.
    onError: () => void report.refetch(),
  })
  const data = report.data
  const conflicts = data?.work.filter((item) => item.conflict) ?? []
  const people = (candidates.data?.users ?? []).filter((u) => u.id !== user.id)
  const chosen = data?.successor
  // Le successeur choisi reste dans la liste, même hors des résultats de la recherche.
  const options = chosen && !people.some((u) => u.id === chosen.id) ? [chosen, ...people] : people
  // Pas de confirmation sur un bilan qui n'est pas encore celui du successeur choisi.
  const blocked =
    !data ||
    report.isPlaceholderData ||
    data.last_admin_spaces.length > 0 ||
    (data.successor_required && !successorId) ||
    conflicts.some((item) => !abandoned.has(key(item)))
  const toggle = (item: DepartureItem, on: boolean) =>
    setAbandoned((prev) => {
      const next = new Set(prev)
      if (on) next.add(key(item))
      else next.delete(key(item))
      return next
    })
  const place = (item: DepartureItem) =>
    t('accountDeletePlace', {
      kind: t(`accountDeleteKind_${item.kind}`),
      space: item.space_name,
      branch: item.branch_label,
    })
  const title = t('accountDeleteTitle', { name })
  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList
          messages={report.error ? errorMessages(t, report.error) : remove.error ? errorMessages(t, remove.error) : []}
        />
        {report.isPending ? <p className="muted">{t('accountDeleteLoading')}</p> : null}
        {data ? (
          <div className="stack">
            <p>{t('accountDeleteIntro')}</p>
            {data.last_admin_spaces.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('accountDeleteLastAdmin')}>
                <p className="text-warn">{t('accountDeleteLastAdmin')}</p>
                <ul className="list-plain small">
                  {data.last_admin_spaces.map((s) => (
                    <li key={s.id}>
                      <Link to={`/spaces/${s.id}`}>{s.name}</Link>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            {data.work.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('accountDeleteWork')}>
                <h3 className="carto-detail-title">{t('accountDeleteWork')}</h3>
                <ul className="list-plain small stack stack-tight">
                  {data.work.map((item) => (
                    <li key={key(item)}>
                      {place(item)}
                      {item.conflict ? (
                        <label className="row">
                          <input
                            type="checkbox"
                            checked={abandoned.has(key(item))}
                            onChange={(e) => toggle(item, e.target.checked)}
                          />
                          {t('accountDeleteConflict')}
                        </label>
                      ) : null}
                    </li>
                  ))}
                </ul>
                {conflicts.length > 0 ? <p className="muted small">{t('accountDeleteConflictHint')}</p> : null}
              </section>
            ) : data.successor_required ? null : (
              <p className="muted small">{t('accountDeleteNoWork')}</p>
            )}
            {/* Un successeur reprend le travail non publié et les connexions personnelles
                (epic deaa6d1c) : le choix se propose dès qu'il y a l'un ou l'autre. */}
            {data.work.length > 0 || data.connections.length > 0 ? (
              <div className="stack stack-tight">
                <div className="field">
                  <label className="field-label" htmlFor="successor-search">
                    {t('accountDeleteSuccessorSearch')}
                  </label>
                  <input
                    id="successor-search"
                    className="input"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="successor">
                    {t('accountDeleteSuccessor')}
                  </label>
                  <select
                    id="successor"
                    className="select"
                    value={successorId}
                    onChange={(e) => {
                      setAbandoned(new Set())
                      setSuccessorId(e.target.value)
                    }}
                  >
                    <option value="">{t('accountDeleteSuccessorNone')}</option>
                    {options.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.display_name ? `${u.display_name} — ${u.email}` : u.email}
                      </option>
                    ))}
                  </select>
                </div>
                <p className="muted small">{t('accountDeleteSuccessorHint')}</p>
                {data.successor_hidden_spaces.length > 0 ? (
                  <p className="text-warn small">
                    {t('accountDeleteHidden', { spaces: data.successor_hidden_spaces.map((s) => s.name).join(', ') })}
                  </p>
                ) : null}
              </div>
            ) : null}
            {data.reviews.length > 0 ? (
              <p className="small">{t('accountDeleteReviews', { count: data.reviews.length })}</p>
            ) : null}
            {data.connections.length > 0 ? (
              <section
                className="stack stack-tight"
                aria-label={t(data.connections_follow ? 'accountDeleteConnectionsFollow' : 'accountDeleteConnections')}
              >
                <h3 className="carto-detail-title">
                  {t(data.connections_follow ? 'accountDeleteConnectionsFollow' : 'accountDeleteConnections')}
                </h3>
                <ul className="list-plain small">
                  {data.connections.map((c) => (
                    <li key={`${c.kind}-${c.label}`}>
                      {t(`accountDeleteConnectionKind_${c.kind}`)} · {c.label}
                      {c.sources ? ` · ${t('accountDeleteConnectionSources', { count: c.sources })}` : null}
                    </li>
                  ))}
                </ul>
                {/* Sans successeur, une connexion citée par des sources publiées les
                    laisserait sans connexion : le serveur exige alors un successeur. */}
                {!data.connections_follow && data.connections.some((c) => c.sources) ? (
                  <p className="text-warn small">{t('accountDeleteConnectionsCited')}</p>
                ) : null}
              </section>
            ) : null}
            {data.secrets.length > 0 ? (
              <section className="stack stack-tight" aria-label={t('accountDeleteSecrets')}>
                <h3 className="carto-detail-title">{t('accountDeleteSecrets')}</h3>
                <ul className="list-plain small">
                  {data.secrets.map((s) => (
                    <li key={s.slug}>{s.label || s.slug}</li>
                  ))}
                </ul>
              </section>
            ) : null}
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-danger"
                busy={remove.isPending}
                busyText={t('accountDeleteBusy')}
                disabled={blocked}
                onClick={() => remove.mutate()}
              >
                {t('accountDeleteConfirm')}
              </BusyButton>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancel')}
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}
