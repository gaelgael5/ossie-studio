import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { PageHeader } from '../components/PageHeader'
import { BranchHistory } from '../components/BranchHistory'
import { useSession } from '../hooks'
import { SpaceTeamsSection } from './SpaceTeamsSection'
import { SpaceConnectionsSection } from './SpaceConnectionsSection'
import { SpaceRightsSection } from './SpaceRightsSection'
import { SpaceColorStyleSection } from './SpaceColorStyleSection'
import { SpaceAbandonedBranchesSection } from './SpaceAbandonedBranchesSection'
import { CreateButton, CreatePanel } from '../components/CreatePanel'
import { BaseBranchPicker } from '../components/BaseBranchPicker'
import { BusyButton } from '../components/BusyButton'
import { RestoreLostDialog, restoreLostPaths } from '../components/RestoreLostDialog'
import { CREDENTIAL_ANCHOR, CredentialBlock } from '../components/CredentialBlock'
import { SpacePlugins } from './SpacePlugins'
import { FichesCheck } from '../cartographie/FichesCheck'
import { WatchPanel } from '../components/BranchWatch'
import { useOptionalWorkspace } from '../workspace'
import { useSpaceCapabilities } from '../spaceCapabilities'

export function SpaceDetailPage() {
  const { t, i18n } = useTranslation()
  const { spaceId = '' } = useParams()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const openCreate = () => {
    setMessages([])
    setCreating(true)
  }
  const closeCreate = () => {
    setCreating(false)
    setChildRef('work/')
  }
  const [notice, setNotice] = useState('')
  const [childRef, setChildRef] = useState('work/')
  const [versionLabel, setVersionLabel] = useState('')
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const session = useSession()
  const canManageTeams = (session.data?.capabilities ?? []).includes('profiles:write')

  const branches = useQuery({
    queryKey: ['branches', spaceId],
    queryFn: () => api.listBranches(spaceId),
  })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['branches', spaceId] })
  const onError = (err: unknown) => {
    setNotice('')
    setMessages(errorMessages(t, err))
  }

  // Repli quand rien de valide n'est enregistré (ticket 86597a46) : la même branche que
  // WorkspaceProvider retient — la sienne si cette fiche est celle de l'espace de travail,
  // sinon la première. Sans lui, la liste montrait la première branche comme regardée et
  // les sections « Mon brouillon » et « Versions » manquaient. Repli purement d'écran,
  // volontaire : enregistrer une branche regardée sans geste de la personne, ou changer le
  // sens de `viewed_branch_id: null` côté serveur, est réservé à Gael.
  const ws = useOptionalWorkspace()
  const listed = branches.data?.branches ?? []
  const valid = (id: string | null | undefined): id is string => !!id && listed.some((b) => b.id === id)
  const recorded = branches.data?.viewed_branch_id
  const wsBranch = ws?.spaceId === spaceId ? ws.branchId : null
  const viewedId = valid(recorded) ? recorded : valid(wsBranch) ? wsBranch : (listed[0]?.id ?? null)
  // Mon brouillon sur la branche regardée : ce que j'ai modifié, pas encore publié.
  const draft = useQuery({
    queryKey: ['draft', spaceId, viewedId],
    queryFn: () => api.myDraft(spaceId, viewedId as string),
    enabled: viewedId !== null,
  })
  const formatDate = (iso: string) =>
    new Intl.DateTimeFormat(i18n.resolvedLanguage, {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(new Date(iso))

  const createChild = useMutation({
    mutationFn: () => api.createChildBranch(spaceId, childRef.trim()),
    onSuccess: async () => {
      closeCreate()
      await invalidate()
    },
    onError,
  })
  const setViewed = useMutation({
    mutationFn: (branchId: string) => api.setViewedBranch(spaceId, branchId),
    onSuccess: invalidate,
    onError,
  })

  const versions = useQuery({
    queryKey: ['versions', spaceId, viewedId],
    queryFn: () => api.listVersions(spaceId, viewedId as string),
    enabled: viewedId !== null,
  })
  const refreshVersionArea = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['versions', spaceId, viewedId] }),
      queryClient.invalidateQueries({ queryKey: ['draft', spaceId, viewedId] }),
    ])
  const createVersion = useMutation({
    mutationFn: () => api.createVersion(spaceId, viewedId as string, versionLabel),
    onSuccess: async (res) => {
      setMessages([])
      setVersionLabel('')
      setNotice(
        res.already_exists
          ? t('versionAlreadyExists', { number: res.number })
          : t('versionCreated', { number: res.number }),
      )
      await refreshVersionArea()
    },
    onError,
  })
  // Décision de Gael (ticket 35c565de) : un retour qui ferait perdre des fichiers créés est
  // refusé par le serveur avec leur liste ; la fenêtre la montre et renvoie la demande avec.
  const [lostAsked, setLostAsked] = useState<{ number: number; paths: string[] } | null>(null)
  const restoreVersion = useMutation({
    mutationFn: ({ number, createdLost }: { number: number; createdLost: string[] }) =>
      api.restoreVersion(spaceId, viewedId as string, number, createdLost),
    onSuccess: async (res) => {
      setLostAsked(null)
      setMessages([])
      setNotice(
        res.already_current
          ? t('versionAlreadyCurrent', { number: res.number })
          : t('versionRestored', { number: res.number }),
      )
      await refreshVersionArea()
    },
    onError: (err, { number }) => {
      const lost = restoreLostPaths(err)
      if (lost) {
        setMessages([])
        setLostAsked({ number, paths: lost })
        return
      }
      setLostAsked(null)
      onError(err)
    },
  })

  // Onglet dans l'URL (?onglet=historique) : un lien ou un rechargement y ramène.
  const [params, setParams] = useSearchParams()
  // « plugins » : ticket a30b4bd8, plugins utilisés sur la branche regardée.
  // « fiches » : ticket 79eb7c44, contrôle des fiches produites de tout l'espace et « Tout
  // régénérer », pour qui peut lire la cartographie de l'espace.
  // Capacités dans CET espace, par le hook commun (ticket 86c29891) : même lecture `/me`,
  // plus les capacités globales ; vides tant qu'elle n'a pas répondu.
  const space = useSpaceCapabilities(spaceId)
  const canReadCarto = space.can('cartographie:read')
  // Créer une branche (fille ou base) : `spaces:branch` ; créer ou restaurer une version :
  // `spaces:version`, comme les routes `branches/child`, `branches/base` et `…/versions`.
  const canBranch = space.can('spaces:branch')
  const canVersion = space.can('spaces:version')
  const onglet = params.get('onglet')
  const tab: 'branches' | 'history' | 'plugins' | 'fiches' =
    onglet === 'historique'
      ? 'history'
      : onglet === 'plugins'
        ? 'plugins'
        : onglet === 'fiches' && canReadCarto
          ? 'fiches'
          : 'branches'
  const setTab = (next: 'branches' | 'history' | 'plugins' | 'fiches') =>
    setParams(
      next === 'history'
        ? { onglet: 'historique' }
        : next === 'plugins'
          ? { onglet: 'plugins' }
          : next === 'fiches'
            ? { onglet: 'fiches' }
            : {},
      { replace: true },
    )

  const data = branches.data
  const hasBase = data?.branches.some((b) => b.kind === 'base') ?? false
  const versionList = versions.data?.versions ?? []

  // `#mon-identifiant` (étape « Enregistrer votre jeton personnel » de l'accueil) : le bloc est
  // en bas de la fiche. On y va dès que la fiche s'affiche, et de nouveau quand les versions,
  // listées au-dessus de lui, l'ont repoussé. Illisibles, elles n'empêchent pas d'y aller.
  const { hash } = useLocation()
  const credential = useRef<HTMLElement>(null)
  const shown = !!data
  const versionsShown = versions.isSuccess
  useEffect(() => {
    if (shown && hash === `#${CREDENTIAL_ANCHOR}`) credential.current?.scrollIntoView?.({ block: 'start' })
  }, [shown, versionsShown, hash])

  return (
    <main>
      <PageHeader
        breadcrumb={
          <>
            <Link to="/">{t('home')}</Link> › <Link to="/spaces">{t('manageSpaces')}</Link>
          </>
        }
        title={t('branchesTitle')}
        subtitle={t('branchesIntro')}
        actions={
          hasBase && canBranch ? (
            <CreateButton open={creating} onOpen={openCreate}>
              {t('newChildButton')}
            </CreateButton>
          ) : null
        }
      />
      <ErrorList messages={messages} />
      {data && !hasBase && canBranch ? (
        <div className="page-section">
          <section className="panel panel-form stack" aria-label={t('newBaseTitle')}>
            <h3 className="panel-title">{t('newBaseTitle')}</h3>
            <p className="muted">{t('baseBranchIntro')}</p>
            <BaseBranchPicker spaceId={spaceId} onDone={invalidate} onError={setMessages} />
          </section>
        </div>
      ) : null}
      {creating && hasBase && canBranch ? (
        <div className="page-section">
          <CreatePanel title={t('newChildTitle')} onCancel={closeCreate}>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                setMessages([])
                createChild.mutate()
              }}
            >
              <div className="field">
                <label className="field-label" htmlFor="child-ref">
                  {t('childNameLabel')}
                </label>
                <input
                  id="child-ref"
                  className="input mono"
                  value={childRef}
                  onChange={(e) => setChildRef(e.target.value)}
                />
                <span className="field-hint">{t('childNameHint')}</span>
              </div>
              <div>
                <BusyButton
                  type="submit"
                  className="btn btn-primary"
                  busy={createChild.isPending}
                  busyText={t('branchCreating')}
                  disabled={!childRef.trim() || childRef.trim().endsWith('/')}
                >
                  {t('createChildButton')}
                </BusyButton>
              </div>
            </form>
          </CreatePanel>
        </div>
      ) : null}
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}

      {data && data.branches.length > 0 ? (
        <>
          <div className="tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'branches'}
              className={`tab${tab === 'branches' ? ' active' : ''}`}
              onClick={() => setTab('branches')}
            >
              {t('tabBranches')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'history'}
              className={`tab${tab === 'history' ? ' active' : ''}`}
              onClick={() => setTab('history')}
            >
              {t('tabHistory')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'plugins'}
              className={`tab${tab === 'plugins' ? ' active' : ''}`}
              onClick={() => setTab('plugins')}
            >
              {t('tabPlugins')}
            </button>
            {canReadCarto ? (
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'fiches'}
                className={`tab${tab === 'fiches' ? ' active' : ''}`}
                onClick={() => setTab('fiches')}
              >
                {t('tabFiches')}
              </button>
            ) : null}
          </div>
          {tab === 'fiches' ? (
            <div className="page-body">
              <FichesCheck
                spaceId={spaceId}
                branchId={viewedId ?? data.branches[0].id}
                readOnly={!space.can('cartographie:write')}
              />
            </div>
          ) : tab === 'plugins' ? (
            <SpacePlugins spaceId={spaceId} fallbackBranchId={viewedId ?? data.branches[0].id} />
          ) : tab === 'branches' ? (
          <>
          <div className="page-body stack">
            <div className="field measure">
              <label className="field-label" htmlFor="viewed">
                {t('viewedBranchLabel')}
              </label>
              <select
                id="viewed"
                className="select"
                value={viewedId ?? ''}
                onChange={(e) => {
                  setNotice('')
                  setViewed.mutate(e.target.value)
                }}
              >
                {data.branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="panel table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('colLabel')}</th>
                    <th>{t('colKind')}</th>
                    <th>{t('colSlug')}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.branches.map((b) => (
                    <tr key={b.id}>
                      <td>{b.label}</td>
                      <td>{b.kind === 'base' ? t('kindBase') : t('kindChild')}</td>
                      <td>
                        <code>{b.git_ref}</code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {viewedId ? (
            <section className="page-section">
              <div className="section-head">
                <h2 className="section-title">{t('draftTitle')}</h2>
              </div>
              <p className="muted">{t('draftIntro')}</p>
              {draft.data && draft.data.count > 0 ? (
                // Le détail est sur l'écran de publication, qui a absorbé la vue
                // « Modifications » (tickets aad1d3c6, 173c6ed6).
                <div className="row">
                  <span>{t('draftCount', { count: draft.data.count })}</span>
                  <Link to={`/spaces/${spaceId}/branches/${viewedId}/publish`} className="btn btn-sm">
                    {t('changesLink')}
                  </Link>
                </div>
              ) : (
                <div className="empty-note">{t('draftEmpty')}</div>
              )}
            </section>
          ) : null}

          {viewedId ? (
            <section className="page-section">
              <div className="section-head">
                <h2 className="section-title">{t('versionsTitle')}</h2>
              </div>
              <p className="muted">{t('versionsIntro')}</p>
              <div className="stack">
                {canVersion ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    setMessages([])
                    createVersion.mutate()
                  }}
                  className="measure"
                >
                  <div className="field">
                    <label className="field-label" htmlFor="versionLabel">
                      {t('versionLabelField')}
                    </label>
                    <div className="field-inline">
                      <input
                        id="versionLabel"
                        className="input"
                        value={versionLabel}
                        onChange={(e) => setVersionLabel(e.target.value)}
                      />
                      <button type="submit" className="btn btn-primary" disabled={createVersion.isPending}>
                        {t('createVersionButton')}
                      </button>
                    </div>
                  </div>
                </form>
                ) : null}
                {versionList.length > 0 ? (
                  <div className="panel table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>{t('colVersionNumber')}</th>
                          <th>{t('colLabel')}</th>
                          <th>{t('colCommit')}</th>
                          <th>{t('colAuthor')}</th>
                          <th>{t('colDate')}</th>
                          <th>{t('colActions')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {versionList.map((v) => (
                          <tr
                            key={v.number}
                            style={
                              selectedVersion === v.number
                                ? { outline: '2px solid currentColor' }
                                : undefined
                            }
                          >
                            <td>{v.number}</td>
                            <td>{v.label}</td>
                            <td>
                              <code>{v.commit.slice(0, 8)}</code>
                            </td>
                            <td>{v.author}</td>
                            <td>{formatDate(v.date)}</td>
                            <td>
                              <div className="actions">
                                {canVersion ? (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  disabled={restoreVersion.isPending}
                                  onClick={() => {
                                    setMessages([])
                                    if (window.confirm(t('restoreVersionConfirm', { number: v.number }))) {
                                      restoreVersion.mutate({ number: v.number, createdLost: [] })
                                    }
                                  }}
                                >
                                  {t('restoreVersion')}
                                </button>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="empty-note">{t('noVersions')}</div>
                )}
              </div>
            </section>
          ) : null}

          {hasBase ? (
            <section className="page-section">
              <WatchPanel target={{ kind: 'space', spaceId }} />
            </section>
          ) : null}

          <section className="page-section" id={CREDENTIAL_ANCHOR} ref={credential}>
            <div className="section-head">
              <h2 className="section-title">{t('myCredentialSection')}</h2>
            </div>
            <CredentialBlock spaceId={spaceId} />
          </section>

          <SpaceTeamsSection spaceId={spaceId} canManage={canManageTeams} />
          </>
          ) : (
            // Le diagramme n'est calculé que lorsque son onglet est ouvert.
            <section className="page-section">
              <div className="section-head">
                <h2 className="section-title">{t('railmapTitle')}</h2>
              </div>
              <p className="muted">{t('railmapIntro')}</p>
              {/* La branche montrée, enregistrée ou de repli (ticket 37b89b0f). */}
              <BranchHistory
                spaceId={spaceId}
                branchId={viewedId}
                selectedVersion={selectedVersion}
                onSelectVersion={setSelectedVersion}
              />
            </section>
          )}
        </>
      ) : (
        <div className="page-body">
          <div className="empty-note">{t('noBranches')}</div>
        </div>
      )}
      {lostAsked ? (
        <RestoreLostDialog
          number={lostAsked.number}
          paths={lostAsked.paths}
          busy={restoreVersion.isPending}
          onConfirm={() => restoreVersion.mutate({ number: lostAsked.number, createdLost: lostAsked.paths })}
          onCancel={() => setLostAsked(null)}
        />
      ) : null}
      {/* Ticket 19a24032 : hors du bloc des branches, pour qu'un espace tout juste créé,
          sans branche encore, laisse déjà son créateur nommer d'autres administrateurs. */}
      {tab === 'branches' || !(data && data.branches.length > 0) ? (
        <>
          {/* Ticket bafcd5de : les connexions de l'espace, hors du bloc des branches pour la
              même raison (un espace sans branche reçoit déjà ses connexions). */}
          <SpaceConnectionsSection spaceId={spaceId} />
          <SpaceRightsSection spaceId={spaceId} />
          <SpaceColorStyleSection spaceId={spaceId} />
          <SpaceAbandonedBranchesSection spaceId={spaceId} />
        </>
      ) : null}

    </main>
  )
}
