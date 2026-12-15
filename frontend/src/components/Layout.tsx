import { type ReactNode, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, sessionCapabilities } from '../apiClient'
import { useSession } from '../hooks'
import { CultureSelector } from '../CultureSelector'
import { useWorkspace } from '../workspace'
import { DraftBar, DraftViewSelect, draftQuery } from './DraftBar'
import { useBranchHead } from '../useBranchHead'
import { Brand, useAppTitle } from './Brand'
import { CompanionDock } from '../companion/CompanionDock'
import { CompanionToggle } from '../companion/CompanionToggle'
import { CompanionProvider, useCompanion } from '../companion/CompanionProvider'
import { COMPANION_PERSONALIZATION_PATH } from '../companion/personalization/paths'
import { ABOUT_NAV, SETTINGS_NAV, SETTINGS_PATH, type NavItem } from './settingsNav'
import { OutdatedWatchesIndicator } from './BranchWatch'


/** Un bloc du menu principal : un menu déroulant qui regroupe des items. */
interface NavGroup {
  key: string
  items: NavItem[]
}

type NavEntry = NavItem | NavGroup

const isGroup = (entry: NavEntry): entry is NavGroup => 'items' in entry

// Menu principal, calqué sur les maquettes.
const MAIN_NAV: NavEntry[] = [
  // « Espaces » n'est plus au menu : on y accède par les réglages (Gael, 08/12/2026).
  // Premier du menu (Gael, epic « Référentiels »).
  { key: 'navReferentiels', to: '/referentiels', capability: 'referentiels:read', prefix: '/referentiels' },
  // Définitions d'entreprise (epic b4ec4298, ticket 2b3be079) : une entrée propre, au
  // même niveau que Référentiels, Cartographie et Contrats ; juste après « Référentiels »
  // (Gael, 03/12/2026 : « passe le menu Définitions après le menu référentiels »).
  { key: 'navDefinitions', to: '/definitions', capability: 'definitions:read', prefix: '/definitions' },
  // Après « Référentiels » (Gael, 01/12/2026 : « passe le menu cartographie après
  // le menu Référentiels »), puis « Définitions » intercalé le 03/12/2026.
  // Des écrans indépendants sous « Cartographie ▾ » (ticket 1bea81d8, Gael).
  {
    key: 'navCartographie',
    items: [
      { key: 'cartoTabTypes', to: '/cartographie/types', capability: 'cartographie:read', prefix: '/cartographie/types' },
      { key: 'cartoTabObjects', to: '/cartographie/objets', capability: 'cartographie:read', prefix: '/cartographie/objets' },
      // « Liaisons » (ticket 12fd37ad) n'est plus au menu : un bouton de la liste des types y
      // mène (Gael, 03/12/2026).
      { key: 'cartoTabModels', to: '/cartographie/modeles', capability: 'cartographie:read', prefix: '/cartographie/modeles' },
      // Les diagrammes de séquence, juste après les modèles (epic « Cartographie —
      // diagrammes de séquence »).
      { key: 'cartoTabSequences', to: '/cartographie/sequences', capability: 'cartographie:read', prefix: '/cartographie/sequences' },
      // Les processus BPMN (epic « Cartographie — processus BPMN », Gael).
      { key: 'cartoTabProcesses', to: '/cartographie/processus', capability: 'cartographie:read', prefix: '/cartographie/processus' },
      // Les décisions DMN, après les processus (epic « Cartographie — décisions DMN »).
      { key: 'cartoTabDecisions', to: '/cartographie/decisions', capability: 'cartographie:read', prefix: '/cartographie/decisions' },
      // Thèmes (epic « Thèmes », ticket eae7f3df) : des répertoires thématiques de raccourcis
      // vers la cartographie et la documentation. Sous « Cartographie », pas au menu du haut
      // (Gael, 04/12/2026 : « il fallait l'ajouter dans Cartographie »).
      { key: 'navThemes', to: '/themes', capability: 'themes:read', prefix: '/themes' },
    ],
  },
  // Bloc « Collecte » : les sources et leur curation (Gael).
  {
    key: 'navCollectGroup',
    items: [
      { key: 'navSources', to: '/sources', capability: 'sources:read', prefix: '/sources' },
      // Ticket 5f34499f (Gael, 15/12/2026) : après « Sources ».
      {
        key: 'navContractExplorer',
        to: '/exploration-contrats',
        capability: 'sources:read',
        prefix: '/exploration-contrats',
      },
      { key: 'navCuration', to: '/curation', capability: 'curation:read', prefix: '/curation' },
    ],
  },
  { key: 'navDomains', to: '/domaines', capability: 'curation:read', prefix: '/domaines' },
  // Espace Contrats (epic « Contrats », ticket 872a2cd7) : après les Modèles
  // (la Cartographie est remontée après les Référentiels le 01/12/2026).
  { key: 'navContrats', to: '/contrats', capability: 'contrats:read', prefix: '/contrats' },
  // Espace Documentation (epic 7609b4d5, ticket ecd59686. Gael, 04/12/2026 : « ajouter un
  // espace documentation dans les menus principaux ») : après les Contrats, dont il
  // montrera aussi les documents.
  { key: 'navDocumentation', to: '/documentation', capability: 'documentation:read', prefix: '/documentation' },
  { key: 'navGovernance', to: '/governance/tags', capability: 'governance:read', prefix: '/governance' },
]


export function Layout({ children }: { children: ReactNode }) {
  const session = useSession()
  const authenticated = session.data?.authenticated ?? false
  const user = session.data?.user
  const caps = sessionCapabilities(session.data)

  if (!authenticated || !user) {
    return (
      <div className="app-shell">
        <div className="topbar-plain">
          <Brand />
          <CultureSelector />
        </div>
        <div className="page">{children}</div>
      </div>
    )
  }

  const can = (capability?: string | string[]) =>
    !capability || (Array.isArray(capability) ? capability : [capability]).some((c) => caps.includes(c))

  return (
    <CompanionProvider email={user.email}>
      <AppShell>
        <AppNav userEmail={user.email} can={can} />
        <CompanionDock>
          <div className="page">
            <BranchDraftBar />
            <SettingsBackLink />
            {children}
          </div>
        </CompanionDock>
      </AppShell>
    </CompanionProvider>
  )
}

/**
 * Sur une page de réglage ouverte à part (pas en place sur la page « Réglages ») : un
 * bouton de retour vers les réglages (Gael, 04/12/2026 : « dans la page on doit avoir un
 * bouton de retour vers la page des réglages »). Posé ici une fois pour toutes ; seulement
 * sur la page d'entrée du réglage, pas sur ses sous-pages, qui ont leur propre retour.
 */
function SettingsBackLink() {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const own = SETTINGS_NAV.some((item) => !item.section && item.to === pathname.replace(/\/$/, ''))
  if (!own) return null
  return (
    <div className="settings-back">
      <Link to={SETTINGS_PATH} className="btn btn-sm">
        {t('settingsBack')}
      </Link>
    </div>
  )
}

/** Volet du compagnon ouvert : la fenêtre se partage, chaque côté défile seul. */
function AppShell({ children }: { children: ReactNode }) {
  const companion = useCompanion()
  return <div className={`app-shell${companion?.open ? ' app-shell-docked' : ''}`}>{children}</div>
}

// Pages sans rapport avec le contenu d'une branche : les Réglages (globaux) et
// les pages personnelles. La barre du brouillon et de la publication n'y a pas
// de sens ; elle n'y est pas affichée.
const OUTSIDE_BRANCH_PREFIXES = [
  SETTINGS_PATH,
  ...SETTINGS_NAV.filter((item) => !item.branch).map((item) => item.prefix),
  ...ABOUT_NAV.map((item) => item.prefix),
  '/agent-connections',
  '/mes-secrets',
  COMPANION_PERSONALIZATION_PATH,
  '/oauth/consent',
]

export function showsBranchDraftBar(pathname: string): boolean {
  return !OUTSIDE_BRANCH_PREFIXES.some((prefix) => pathname.startsWith(prefix))
}

function BranchDraftBar() {
  const ws = useWorkspace()
  const { pathname } = useLocation()
  const shown = showsBranchDraftBar(pathname)
  // Le bandeau ne s'affiche que s'il a quelque chose d'urgent à dire (voir
  // DraftBar) : plus besoin de le replier en mode lecture (4e287004).
  // Hors branche, inutile de suivre la tête de la branche non plus.
  useBranchHead(shown ? ws.spaceId : null, shown ? ws.branchId : null)
  if (!shown || !ws.spaceId || !ws.branchId) return null
  return <DraftBar spaceId={ws.spaceId} branchId={ws.branchId} />
}

/** Vue de la branche et publication, dans le menu du haut (ticket e7e377b0). La vue
 * de la branche : seulement sur les écrans d'une branche (`shown`). Le nombre de
 * modifications et le lien Publier : sur toutes les pages, dès qu'un espace et une
 * branche sont choisis (Gael, 07/12/2026 : « je voudrais le voir tout le temps » ;
 * il n'apparaissait qu'en revenant à l'accueil). */
function useBranchDraft() {
  const ws = useWorkspace()
  const { pathname } = useLocation()
  const known = !!ws.spaceId && !!ws.branchId
  const shown = showsBranchDraftBar(pathname) && known
  const draft = useQuery({
    ...draftQuery(ws.spaceId as string, ws.branchId as string),
    enabled: known,
  })
  const count = known ? (draft.data?.count ?? 0) : 0
  return { spaceId: ws.spaceId, branchId: ws.branchId, shown, count }
}

function WorkspaceChips() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (ws.spaces.length === 0) {
    return (
      <>
        <span className="ctx-chip" aria-disabled="true" title={t('navNoSpace')}>
          {t('navSpaceLabel')}
          {' : —'}
        </span>
      </>
    )
  }
  // Pas de choix de branche dans l'en-tête (Gael, 07/12/2026 : « s'il faut l'afficher,
  // c'est dans la publication ») : l'application suit la branche regardée de l'espace,
  // réglée dans sa fiche (onglet Branches) ; la page Publier dit sur quelle branche on publie.
  return (
    <>
      <select
        className="ctx-select"
        aria-label={t('navSpaceLabel')}
        value={ws.spaceId ?? ''}
        onChange={(e) => ws.setSpace(e.target.value)}
      >
        {ws.spaces.map((s) => (
          <option key={s.id} value={s.id}>
            {`${t('navSpaceLabel')} : ${s.name}`}
          </option>
        ))}
      </select>
    </>
  )
}

function AppNav({
  userEmail,
  can,
}: {
  userEmail: string
  can: (capability?: string | string[]) => boolean
}) {
  const { t } = useTranslation()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [userOpen, setUserOpen] = useState(false)
  const branchDraft = useBranchDraft()
  const companion = useCompanion()
  const userRef = useRef<HTMLDivElement>(null)

  // Fermer le menu de l'utilisateur au changement de route.
  useEffect(() => {
    setUserOpen(false)
  }, [location.pathname])

  // Fermer au clic en dehors.
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (userRef.current && !userRef.current.contains(e.target as Node)) setUserOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const logout = useMutation({
    mutationFn: () => api.logout(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['session'] })
      navigate('/login')
    },
  })

  const isActive = (prefix: string) => location.pathname.startsWith(prefix)
  // Plus de menu « Réglages » dans le bandeau (Gael, 04/12/2026) : un lien du menu de
  // l'utilisateur mène à la page qui les rassemble tous.
  const hasSettings = SETTINGS_NAV.some((item) => can(item.capability))
  const appTitle = useAppTitle()
  const aboutItems = ABOUT_NAV.filter((item) => item.to && can(item.capability))

  return (
    <nav className="topnav" aria-label={appTitle}>
      <Brand home />
      <div className="topnav-menu">
        {MAIN_NAV.map((item) => {
          if (isGroup(item)) {
            const items = item.items.filter((child) => child.to && can(child.capability))
            return items.length > 0 ? (
              <NavDropdown key={item.key} label={t(item.key)} items={items} isActive={isActive} />
            ) : null
          }
          const label = t(item.key)
          if (!item.to) {
            return (
              <span
                key={item.key}
                className="topnav-item"
                aria-disabled="true"
                title={t('navNotReady')}
              >
                {label}
              </span>
            )
          }
          if (!can(item.capability)) return null
          return (
            <Link
              key={item.key}
              to={item.to}
              className={`topnav-item${isActive(item.prefix) ? ' active' : ''}`}
            >
              {label}
            </Link>
          )
        })}
      </div>
      <div className="topnav-right">
        <WorkspaceChips />
        {/* Sources et espaces à mettre à jour (ticket ccb505f1), caché à zéro. */}
        <OutdatedWatchesIndicator />
        <CompanionToggle />
        {branchDraft.shown ? (
          <DraftViewSelect spaceId={branchDraft.spaceId as string} branchId={branchDraft.branchId as string} />
        ) : null}
        <div className="topnav-dropdown" ref={userRef}>
          <button
            type="button"
            className="topnav-user"
            aria-haspopup="true"
            aria-expanded={userOpen}
            onClick={() => setUserOpen((v) => !v)}
          >
            {userEmail}
            {branchDraft.count > 0 ? (
              <span className="topnav-badge" aria-label={t('draftToPublish', { count: branchDraft.count })}>
                {branchDraft.count}
              </span>
            ) : null}
            {' ▾'}
          </button>
          {userOpen ? (
            <div className="topnav-dropdown-menu" role="menu">
              {branchDraft.count > 0 ? (
                <>
                  <Link
                    to={`/spaces/${branchDraft.spaceId}/branches/${branchDraft.branchId}/publish`}
                    role="menuitem"
                    className="menuitem-strong"
                  >
                    {t('draftPublishLinkCount', { count: branchDraft.count })}
                  </Link>
                  <hr className="menu-sep" />
                </>
              ) : null}
              <Link to="/agent-connections" role="menuitem" onClick={() => setUserOpen(false)}>
                {t('navAgentConnections')}
              </Link>
              {/* Personnalisation du compagnon (ticket 89ec7140) : absente sans compagnon accepté. */}
              {companion?.companion ? (
                <Link to={COMPANION_PERSONALIZATION_PATH} role="menuitem" onClick={() => setUserOpen(false)}>
                  {t('navCompanionPersonalization')}
                </Link>
              ) : null}
              <Link to="/mes-secrets" role="menuitem" onClick={() => setUserOpen(false)}>
                {t('navMySecrets')}
              </Link>
              {hasSettings ? (
                <Link to={SETTINGS_PATH} role="menuitem" onClick={() => setUserOpen(false)}>
                  {t('navSettings')}
                </Link>
              ) : null}
              {/* Bloc « À propos » (Gael, 04/12/2026) : Historique et Licences, qui ne sont
                  pas des réglages. Les Licences sont ouvertes à tous : le bloc n'est jamais vide. */}
              {aboutItems.length > 0 ? (
                <>
                  <hr className="menu-sep" />
                  <div className="menu-section-title" role="presentation">
                    {t('navAbout')}
                  </div>
                  {aboutItems.map((item) => (
                    <Link key={item.key} to={item.to as string} role="menuitem" onClick={() => setUserOpen(false)}>
                      {t(item.key)}
                    </Link>
                  ))}
                </>
              ) : null}
              {/* La langue vit dans le menu de l'utilisateur (ticket bce4852a, Gael :
                  « tu bascules le menu de langue dans le menu utilisateur »). Avant
                  connexion, elle reste dans le bandeau simple. */}
              <hr className="menu-sep" />
              <div className="menu-lang">
                <CultureSelector />
              </div>
              <hr className="menu-sep" />
              <button
                type="button"
                className="btn btn-sm"
                style={{ margin: 6 }}
                onClick={() => logout.mutate()}
              >
                {t('logout')}
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </nav>
  )
}

/** Un menu déroulant du menu principal (bloc « Collecte », « Cartographie ») : actif
 * quand une de ses pages est ouverte ; se ferme au changement de page et au clic
 * en dehors. */
function NavDropdown({
  label,
  items,
  isActive,
}: {
  label: string
  items: NavItem[]
  isActive: (prefix: string) => boolean
}) {
  const { t } = useTranslation()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    setOpen(false)
  }, [location.pathname])

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const active = items.some((item) => isActive(item.prefix))
  return (
    <div className="topnav-dropdown" ref={ref}>
      <button
        type="button"
        className={`topnav-item${active ? ' active' : ''}`}
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {label}
        {' ▾'}
      </button>
      {open ? (
        <div className="topnav-dropdown-menu" role="menu">
          {items.map((item) => (
            <Link
              key={item.key}
              to={item.to as string}
              role="menuitem"
              className={isActive(item.prefix) ? 'active' : undefined}
            >
              {t(item.key)}
            </Link>
          ))}
        </div>
      ) : null}
    </div>
  )
}
