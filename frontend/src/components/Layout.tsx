import { type ReactNode, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, sessionCapabilities } from '../apiClient'
import { useSession } from '../hooks'
import { errorMessages } from '../errors'
import { CultureSelector } from '../CultureSelector'
import { useWorkspace } from '../workspace'
import { DraftBar, DraftViewSelect, draftQuery } from './DraftBar'
import { useBranchHead } from '../useBranchHead'
import { Brand, useAppTitle } from './Brand'
import { useNoSpace } from './NoSpaceNote'
import { BarSelect } from './BarSelect'
import { useBarFit } from './useBarFit'
import { CompanionDock } from '../companion/CompanionDock'
import { CompanionToggle } from '../companion/CompanionToggle'
import { CompanionProvider, useCompanion } from '../companion/CompanionProvider'
import { REMARKS_CAPABILITY, RemarksProvider } from '../remarks/RemarksProvider'
import { RemarksToggle } from '../remarks/RemarksToggle'
import { RemarksEnvelope } from '../remarks/RemarksEnvelope'
import { MY_REMARKS_PATH, useUnreadRemarks } from '../remarks/inbox'
import { COMPANION_PERSONALIZATION_PATH } from '../companion/personalization/paths'
import { ABOUT_NAV, SETTINGS_NAV, SETTINGS_PATH, type NavItem } from './settingsNav'
import { MAIN_NAV, isGroup } from './mainNav'
import { OutdatedWatchesIndicator } from './BranchWatch'
import { GlobalSearchButton, GlobalSearchProvider } from '../search/GlobalSearch'


export function Layout({ children }: { children: ReactNode }) {
  const session = useSession()
  const authenticated = session.data?.authenticated ?? false
  const user = session.data?.user
  // Usage exprès de l'union : le menu montre les pages ouvrables, quel que soit l'espace ;
  // chaque écran d'un espace relit ses droits par `useSpaceCapabilities`.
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
      {/* Les remarques de l'objet regardé : un onglet du volet droit (epic « Remarques »). */}
      <RemarksProvider>
        {/* La recherche globale (Ctrl+K, ⌘K sur Mac), ouverte de n'importe quelle page. */}
        <GlobalSearchProvider can={can}>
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
        </GlobalSearchProvider>
      </RemarksProvider>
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

/** Vue de la branche et publication, dans la barre du haut. La vue de la branche (ticket
 * e7e377b0) : seulement sur les écrans d'une branche (`shown`). « Publier (N) » : sur toutes
 * les pages, dès qu'un espace et une branche sont choisis (Gael, 07/12/2026 : « je voudrais
 * le voir tout le temps » ; il n'apparaissait qu'en revenant à l'accueil). Un bouton de la
 * barre, et non plus une ligne du menu de l'utilisateur (Gael, 30/12/2026) : rangé sous
 * l'adresse mail, on ne le trouvait pas. */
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
  const noSpace = useNoSpace()
  if (ws.spaces.length === 0) {
    // Même règle que les écrans (`NoSpaceNote`) : « aucun espace » seulement une fois la liste lue.
    const title = ws.spacesError
      ? errorMessages(t, ws.spacesError).join(' ')
      : ws.knownSpaceId === null
        ? noSpace.text
        : t('loading')
    return (
      <>
        <span className="ctx-chip" aria-disabled="true" title={title}>
          {t('navSpaceLabel')}
          {' : —'}
        </span>
      </>
    )
  }
  // Pas de choix de branche dans l'en-tête (Gael, 07/12/2026 : « s'il faut l'afficher,
  // c'est dans la publication ») : l'application suit la branche regardée de l'espace,
  // réglée dans sa fiche (onglet Branches) ; la page Publier dit sur quelle branche on publie.
  const label = (name: string) => `${t('navSpaceLabel')} : ${name}`
  const current = ws.spaces.find((s) => s.id === ws.spaceId)?.name ?? '—'
  return (
    <BarSelect
      aria-label={t('navSpaceLabel')}
      title={label(current)}
      value={ws.spaceId ?? ''}
      onChange={(e) => ws.setSpace(e.target.value)}
      face={
        <>
          <span className="bar-space-label">{label('')}</span>
          <span className="bar-space-name">{current}</span>
        </>
      }
    >
      {ws.spaces.map((s) => (
        <option key={s.id} value={s.id}>
          {label(s.name)}
        </option>
      ))}
    </BarSelect>
  )
}

/** Les initiales d'une adresse mail, pour la pastille de la barre : « lea.martin@… » → LM,
 * « lea@… » → LE. */
export function initials(email: string): string {
  const name = email.split('@')[0]
  const words = name.split(/[._+-]+/).filter(Boolean)
  return (words.length > 1 ? words[0][0] + words[1][0] : name.slice(0, 2)).toUpperCase()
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
  const barRef = useRef<HTMLElement>(null)
  useBarFit(barRef)
  // Remarques où l'on est tagué (epic « Remarques », ticket 4) : sans le droit sur aucun
  // espace, ni enveloppe ni menu.
  const canRemarks = can(REMARKS_CAPABILITY)
  const unreadRemarks = useUnreadRemarks(canRemarks)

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
    <nav className="topnav" aria-label={appTitle} ref={barRef}>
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
        <GlobalSearchButton />
        <WorkspaceChips />
        {/* Sources et espaces à mettre à jour (ticket ccb505f1), caché à zéro. */}
        <OutdatedWatchesIndicator />
        <RemarksToggle />
        <CompanionToggle />
        {branchDraft.shown ? (
          <DraftViewSelect spaceId={branchDraft.spaceId as string} branchId={branchDraft.branchId as string} />
        ) : null}
        {branchDraft.count > 0 ? (
          <Link
            to={`/spaces/${branchDraft.spaceId}/branches/${branchDraft.branchId}/publish`}
            className="topnav-publish"
          >
            {t('draftPublishLinkCount', { count: branchDraft.count })}
          </Link>
        ) : null}
        <div className="topnav-dropdown" ref={userRef}>
          <button
            type="button"
            className="topnav-user"
            aria-haspopup="true"
            aria-expanded={userOpen}
            onClick={() => setUserOpen((v) => !v)}
          >
            <span className="topnav-user-mail">{userEmail}</span>
            <span className="topnav-user-initials" aria-hidden="true" title={userEmail}>
              {initials(userEmail)}
            </span>
            <RemarksEnvelope count={unreadRemarks} />
            {' ▾'}
          </button>
          {userOpen ? (
            <div className="topnav-dropdown-menu" role="menu">
              {/* La barre n'en montre que les initiales quand la place manque. */}
              <div className="menu-mail" role="presentation">
                {userEmail}
              </div>
              <hr className="menu-sep" />
              {canRemarks ? (
                <Link
                  to={MY_REMARKS_PATH}
                  role="menuitem"
                  className={unreadRemarks > 0 ? 'menuitem-strong' : undefined}
                  onClick={() => setUserOpen(false)}
                >
                  {t('navMyRemarks')}
                  {unreadRemarks > 0 ? (
                    <span className="topnav-badge" aria-label={t('remarksUnreadBadge', { count: unreadRemarks })}>
                      {unreadRemarks}
                    </span>
                  ) : null}
                </Link>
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
