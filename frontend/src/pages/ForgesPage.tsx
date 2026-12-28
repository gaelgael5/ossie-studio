import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, sessionCapabilities } from '../apiClient'
import type { Connection, ForgeSpec } from '../apiClient'
import { errorMessages } from '../errors'
import { useGlobalCan, useSession } from '../hooks'
import { ErrorList } from '../components/ErrorList'
import { PageHeader, SettingsCrumb } from '../components/PageHeader'
import { ForgePopup, forgeName } from '../components/ForgePopup'
import { AttachSpace, OwnerBadge } from '../components/ConnectionOwnership'
import { ConnectionStatus } from '../components/ConnectionStatus'
import { ConnectionFilter, NO_FILTER, matchesFilter } from '../components/ConnectionFilter'
import { BusyButton } from '../components/BusyButton'
import { DatabasesSection } from './DatabasesSection'

// Panneau de la connexion sélectionnée : dépôts lisibles et « utilisée par ».
function ConnectionPanel({ connection }: { connection: Connection }) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState('')
  const valid = connection.last_status === 'valid'
  // La connexion d'une autre personne, que voit l'administrateur global : il la gère mais
  // ne se sert pas de son jeton (ticket 88bc0595), le serveur lui refuse donc la liste des
  // dépôts. Le panneau ne la demande pas et n'affiche pas « 0 dépôt » (ticket 2d020bda).
  const explorable = connection.owner !== 'person'
  const repos = useQuery({
    queryKey: ['repos', connection.id],
    queryFn: () => api.listConnectionRepositories(connection.id),
    enabled: valid && explorable,
  })
  const all = repos.data?.repositories ?? []
  const shown = all.filter((r) => r.full_name.toLowerCase().includes(filter.toLowerCase()))

  return (
    <section className="panel stack">
      <h3 className="panel-title">{connection.label}</h3>
      <p>
        {t('connectedAs', {
          identity: connection.identity,
          slug: connection.secret_slug,
          category: connection.forge,
        })}
      </p>
      <p className="muted">{t('connectionUsageHint')}</p>
      {!valid ? (
        <p className="text-danger">{t('panelError')}</p>
      ) : !explorable ? null : (
        <>
          <p>{t('repositoriesReadable', { count: repos.data?.total ?? 0 })}</p>
          <input
            className="input"
            aria-label={t('filterRepos')}
            placeholder={t('filterRepos')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          {shown.length > 0 ? (
            <ul className="list-plain stack stack-tight">
              {shown.slice(0, 50).map((r) => (
                <li key={r.full_name}>
                  <code>{r.full_name}</code>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">{t('noRepos')}</p>
          )}
        </>
      )}
    </section>
  )
}

// Ticket afb659c1 : à qui sont les connexions de cette page, et où se déclarent celles
// qu'une équipe partage, avec les réglages des espaces que la personne administre.
function PersonalIntro({ othersListed }: { othersListed: boolean }) {
  const { t } = useTranslation()
  const caps = sessionCapabilities(useSession().data)
  const spaces = useQuery({ queryKey: ['spaces'], queryFn: api.listSpaces })
  const administered = caps.includes('spaces:read')
    ? (spaces.data?.spaces ?? []).filter((s) => s.my_rights?.includes('spaces:admin'))
    : []
  return (
    <div className="info-note">
      <p>
        {t('connectionsPersonalIntro')}
        {othersListed ? ` ${t('connectionsPersonalOthers')}` : null}
      </p>
      {administered.length > 0 ? (
        <p>
          {t('connectionsSpaceSettings')}{' '}
          {administered.map((s, i) => (
            <span key={s.id}>
              {i > 0 ? ', ' : null}
              <Link to={`/spaces/${s.id}`}>{s.name}</Link>
            </span>
          ))}
        </p>
      ) : null}
    </div>
  )
}

export function ForgesPage() {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  // Écrire une connexion exige `connections:write` (toutes les routes). Le serveur ne liste que
  // les connexions de la personne (ou de l'application pour l'administrateur) : qui la voit la gère.
  const canWrite = useGlobalCan()('connections:write')
  const [messages, setMessages] = useState<string[]>([])
  const [menuOpen, setMenuOpen] = useState(false)
  const [menuSearch, setMenuSearch] = useState('')
  const [popupForge, setPopupForge] = useState<ForgeSpec | null>(null)
  const [editing, setEditing] = useState<Connection | null>(null)
  const [selected, setSelected] = useState('')
  const [deleting, setDeleting] = useState('')
  const [alsoDeleteSecret, setAlsoDeleteSecret] = useState(false)
  const [filter, setFilter] = useState(NO_FILTER)

  // La même lecture que la section des bases : le filtre porte sur les deux listes.
  const databases = useQuery({ queryKey: ['db-connections'], queryFn: api.listDbConnections })
  const list = useQuery({ queryKey: ['connections'], queryFn: api.listConnections })
  const forges = useQuery({ queryKey: ['forges'], queryFn: api.listForges })
  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ['connections'] })
    await queryClient.invalidateQueries({ queryKey: ['secrets'] })
  }
  // Les erreurs de la page elle-même (suppression refusée). Celles d'une popup
  // s'affichent dans la popup et partent avec elle (ticket fd8223ac, qui remplace
  // l'effacement à la fermeture du bug 5f349b17) ; écart assumé avec la maquette qui les
  // plaçait sous l'en-tête (ticket 654ad7cb).
  const onError = (err: unknown) => setMessages(errorMessages(t, err))
  const closePopup = () => {
    setPopupForge(null)
    setEditing(null)
  }

  // Une erreur de requête (504 du relais, panne) s'affiche (ticket 153d3873) ; un refus de
  // la forge, lui, est une réponse 200 qui met la ligne à jour, sans message.
  const test = useMutation({
    mutationFn: (id: string) => api.testConnection(id),
    onMutate: () => setMessages([]),
    onSuccess: invalidate,
    onError,
  })
  const remove = useMutation({
    mutationFn: ({ id, deleteSecret }: { id: string; deleteSecret: boolean }) =>
      api.deleteConnection(id, deleteSecret),
    onSuccess: async () => {
      setDeleting('')
      setAlsoDeleteSecret(false)
      setSelected('')
      await invalidate()
    },
    onError,
  })

  const formatDate = (iso: string | null) =>
    iso ? new Intl.DateTimeFormat(i18n.resolvedLanguage).format(new Date(iso)) : t('neverChecked')
  const forgeSpecs = forges.data?.forges ?? []
  const menuForges = forgeSpecs.filter((f) =>
    forgeName(t, f.forge).toLowerCase().includes(menuSearch.toLowerCase()),
  )
  const connections = list.data?.connections ?? []
  const shown = connections.filter((c) => matchesFilter(c, filter))
  const everything = [...connections, ...(databases.data?.connections ?? [])]
  // Seul l'administrateur global reçoit les connexions des autres : le filtre est pour lui.
  const othersListed = everything.some((c) => c.owner === 'person')
  const selectedConnection = connections.find((c) => c.id === selected)
  const openEdit = (c: Connection) => {
    setMessages([])
    setPopupForge(null)
    setMenuOpen(false)
    setSelected(c.id)
    // La fiche reste consultable (dépôts lisibles) ; le formulaire de modification seulement
    // pour qui peut écrire les connexions.
    setEditing(canWrite ? c : null)
  }
  const editingSpec = editing ? forgeSpecs.find((f) => f.forge === editing.forge) : undefined

  return (
    <main>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('forgesTitle')} subtitle={t('forgesIntro')} />
      <PersonalIntro othersListed={othersListed} />
      {othersListed ? <ConnectionFilter connections={everything} value={filter} onChange={setFilter} /> : null}
      <ErrorList messages={messages} />

      <section className="page-section">
        <div className="section-head">
          <h2 className="section-title">{t('forgesList')}</h2>
          {canWrite ? (
          <div className="menu-anchor">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setMenuOpen((v) => !v)
                if (popupForge || editing) closePopup()
              }}
            >
              {t('addForge')}
            </button>
            {menuOpen ? (
              <div className="menu-popover">
                <input
                  className="input"
                  aria-label={t('searchForge')}
                  placeholder={t('searchForge')}
                  value={menuSearch}
                  onChange={(e) => setMenuSearch(e.target.value)}
                />
                <ul className="list-plain">
                  {menuForges.map((f) => (
                    <li key={f.forge}>
                      <button
                        type="button"
                        className="menu-item"
                        onClick={() => {
                          setMessages([])
                          setPopupForge(f)
                          setEditing(null)
                          setMenuOpen(false)
                          setMenuSearch('')
                        }}
                      >
                        {forgeName(t, f.forge)} — {t(`precision_${f.forge}`)}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
          ) : null}
        </div>

        {popupForge && canWrite ? (
          <ForgePopup key={popupForge.forge} spec={popupForge} onClose={closePopup} invalidate={invalidate} />
        ) : null}
        {editing && editingSpec ? (
          <ForgePopup
            key={editing.id}
            spec={editingSpec}
            editing={editing}
            onClose={closePopup}
            invalidate={invalidate}
          />
        ) : null}

        {shown.length > 0 ? (
          <div className="panel table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('colLabel')}</th>
                  <th>{t('colForge')}</th>
                  <th>{t('colUrl')}</th>
                  <th>{t('colIdentity')}</th>
                  <th>{t('colStatus')}</th>
                  <th>{t('colLastCheck')}</th>
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((c) => (
                  // Toute la ligne ouvre la modification (et le panneau des dépôts) ;
                  // les boutons d'action arrêtent la propagation.
                  <tr
                    key={c.id}
                    className={editing?.id === c.id ? 'row-clickable selected' : 'row-clickable'}
                    tabIndex={0}
                    aria-label={t('editConnectionNamed', { label: c.label })}
                    onClick={() => openEdit(c)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && e.target === e.currentTarget) openEdit(c)
                    }}
                  >
                    <td>
                      <span className="link-like">{c.label}</span> <OwnerBadge connection={c} />
                      <div className="mono muted small">{c.slug}</div>
                      {canWrite && c.needs_space ? (
                        <AttachSpace kind="forge" connectionId={c.id} invalidate={invalidate} />
                      ) : null}
                    </td>
                    <td>{forgeName(t, c.forge)}</td>
                    <td>
                      <code>{c.url}</code>
                    </td>
                    <td>{c.identity}</td>
                    <td>
                      <ConnectionStatus status={c.last_status} errorCode={c.last_error_code} />
                    </td>
                    <td>{formatDate(c.last_checked_at)}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {canWrite ? (
                      <div className="actions">
                        <BusyButton
                          type="button"
                          className="btn btn-sm"
                          busy={test.isPending && test.variables === c.id}
                          busyText={t('testRunning')}
                          onClick={() => test.mutate(c.id)}
                        >
                          {t('test')}
                        </BusyButton>

                        {deleting === c.id ? (
                          <div className="stack stack-tight">
                            {c.secret_used_by_others > 0 ? (
                              <span>
                                {t('deleteConnectionSecretShared', {
                                  slug: c.secret_slug,
                                  count: c.secret_used_by_others,
                                })}
                              </span>
                            ) : !c.secret_deletable ? null : (
                              // Ticket 0c59c37d : la case n'est proposée que si le secret partira
                              // (le serveur répond 204 même quand il le garde).
                              <label className="check">
                                <input
                                  type="checkbox"
                                  checked={alsoDeleteSecret}
                                  onChange={(e) => setAlsoDeleteSecret(e.target.checked)}
                                />
                                {t('deleteAlsoSecretNamed', { label: c.secret_label, slug: c.secret_slug })}
                              </label>
                            )}
                            <span className="actions">
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                onClick={() => remove.mutate({ id: c.id, deleteSecret: alsoDeleteSecret })}
                              >
                                {t('confirmDelete')}
                              </button>
                              <button type="button" className="btn btn-sm" onClick={() => setDeleting('')}>
                                {t('cancel')}
                              </button>
                            </span>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => {
                              setMessages([])
                              setAlsoDeleteSecret(false)
                              setDeleting(c.id)
                            }}
                          >
                            {t('delete')}
                          </button>
                        )}
                      </div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-note">
            {t(connections.length > 0 ? 'connectionFilterNone' : 'noConnections')}
          </div>
        )}

        {selectedConnection ? <ConnectionPanel connection={selectedConnection} /> : null}
      </section>

      <DatabasesSection filter={othersListed ? filter : NO_FILTER} />
    </main>
  )
}
