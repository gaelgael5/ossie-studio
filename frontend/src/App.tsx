import { type ReactElement, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, Route, Routes, useLocation, useSearchParams } from 'react-router'
import { Layout } from './components/Layout'
import { cultureOf } from './culture'
import { useSession } from './hooks'
import { sessionCapabilities } from './apiClient'
import { SetupPage } from './pages/SetupPage'
import { LoginPage } from './pages/LoginPage'
import { LicencesPage } from './pages/LicencesPage'
import { AboutPage } from './pages/AboutPage'
import { ForgotPasswordPage, ResetPasswordPage, SignupConfirmPage, SignupPage } from './pages/AccountPages'
import { HomePage } from './pages/HomePage'
import { WelcomeGate } from './pages/WelcomePage'
import { MySecretsPage, SecretsPage } from './pages/SecretsPage'
import { MyRemarksPage } from './remarks/MyRemarksPage'
import { MY_REMARKS_PATH } from './remarks/inbox'
import { CompanionsPage } from './pages/CompanionsPage'
import { ForgesPage } from './pages/ForgesPage'
import { SpacesPage } from './pages/SpacesPage'
import { SpaceDetailPage } from './pages/SpaceDetailPage'
import { PublishPage } from './pages/PublishPage'
import { GovernanceTagsPage } from './pages/GovernanceTagsPage'
import { GovernanceTagRulesPage } from './pages/GovernanceTagRulesPage'
import { GovernanceRelationProfilesPage } from './pages/GovernanceRelationProfilesPage'
import { GovernanceClassificationRulesPage } from './pages/GovernanceClassificationRulesPage'
import { GovernanceCertificationsPage } from './pages/GovernanceCertificationsPage'
import { GovernanceClassificationsPage } from './pages/GovernanceClassificationsPage'
import { GovernanceInvalidValuesPage } from './pages/GovernanceInvalidValuesPage'
import { GovernanceRemount } from './components/GovernanceFrame'
import { SourcesPage } from './pages/SourcesPage'
import { ContractExplorerPage } from './pages/ContractExplorerPage'
import { CurationPage } from './pages/CurationPage'
import { HistoryPage } from './pages/HistoryPage'
import { SettingsPage } from './pages/SettingsPage'
import { DomainPage, DomainsPage } from './pages/DomainsPage'
import { CartographiePage } from './pages/CartographiePage'
import { CartoTypePage } from './cartographie/CartoTypePage'
import { CartoObjectPage } from './cartographie/CartoObjectPage'
import { CartoModelPage } from './cartographie/CartoModelPage'
import { CartoDecisionPage } from './cartographie/CartoDecisionPage'
import { DmnSettingsPage } from './cartographie/DmnSettingsPage'
import { SequenceIconsPage } from './cartographie/SequenceIconsPage'
import { CartoSequencePage } from './cartographie/CartoSequencePage'
import { ContratPage } from './contrats/ContratPage'
import { ContratsPage } from './contrats/ContratsPage'
import { DefinitionPage } from './definitions/DefinitionPage'
import { DefinitionsPage } from './definitions/DefinitionsPage'
import { DocumentationPage } from './documentation/DocumentationPage'
import { ThemePage } from './themes/ThemePage'
import { ThemesPage } from './themes/ThemesPage'
import { CartoProcessPage } from './cartographie/CartoProcessPage'
import { CartoLiaisonsPage } from './cartographie/CartoLiaisonsPage'
import { CartoImportRunPage, ReferentielImportRunPage } from './imports/ImportRunPage'
import { ImportContractsPage } from './imports/ImportContractsPage'
import { IMPORT_CONTRACTS_PATH, IMPORT_CONTRACTS_READ } from './imports/importContractPaths'
import { ReferentielsPage } from './pages/ReferentielsPage'
import { SourceDetailPage } from './pages/SourceDetailPage'
import { ParsingPluginsPage } from './pages/ParsingPluginsPage'
import { WorkspaceProvider } from './workspace'
import { IdentityBoundary } from './identityBoundary'
import { Toaster } from './components/Toast'
import { ErrorBoundary } from './components/ErrorBoundary'
import { ProfilesPage } from './pages/ProfilesPage'
import { TeamsPage } from './pages/TeamsPage'
import { UsersPage } from './pages/UsersPage'
import { AgentProfilesPage } from './pages/AgentProfilesPage'
import { ConsentPage } from './pages/ConsentPage'
import { AgentConnectionsPage } from './pages/AgentConnectionsPage'
import { CompanionPersonalizationPage } from './pages/CompanionPersonalizationPage'
import { COMPANION_PERSONALIZATION_PATH } from './companion/personalization/paths'
import { loginWithNext, safeNext } from './safeNext'
import { StatusPage } from './StatusPage'

/** Déjà connecté sur /login : on va là où la connexion devait ramener. */
/** Ancienne adresse de l'écran « Modifications » : la publication l'a absorbé. */
function ChangesToPublish() {
  const { pathname } = useLocation()
  return <Navigate to={pathname.replace(/\/changes$/, '/publish')} replace />
}

function AfterLogin() {
  const [params] = useSearchParams()
  return <Navigate to={safeNext(params.get('next')) ?? '/'} replace />
}

/** Vers la page de connexion, qui ramènera ensuite à la page demandée (chemin et
 *  paramètres) : un lien ouvert sans session, ou une session expirée pendant l'usage
 *  (ticket G3). L'accueil n'a pas besoin d'être nommé. */
function ToLogin() {
  const location = useLocation()
  const asked = location.pathname + location.search
  return <Navigate to={asked === '/' ? '/login' : loginWithNext(asked)} replace />
}

/** Page réservée aux personnes connectées, qui y revient après la connexion. */
function RequireLogin({ authenticated, children }: { authenticated: boolean; children: ReactElement }) {
  return authenticated ? children : <ToLogin />
}

export function App() {
  // Au-dessus de WorkspaceProvider : son espace et sa branche repartent de zéro quand la
  // personne change (ticket a351fa03).
  // Périmètre d'erreur de dernier recours (enabler G11) : une exception hors d'une page
  // (menu, en-tête) donne un message au lieu d'une page blanche.
  return (
    <ErrorBoundary>
      <IdentityBoundary>
        <WorkspaceProvider>
          <AppRoutes />
          <Toaster />
        </WorkspaceProvider>
      </IdentityBoundary>
    </ErrorBoundary>
  )
}

function AppRoutes() {
  const { t, i18n } = useTranslation()
  const session = useSession()
  const { pathname } = useLocation()

  // Une fois connecté, la culture du compte l'emporte et le navigateur la retient
  // (ticket 27392178 ; une ancienne langue `fr` se relit `fr-FR`). Valeur inconnue → on
  // ne force rien.
  const accountCulture = cultureOf(session.data?.culture || session.data?.language)
  const isAuthenticated = session.data?.authenticated
  useEffect(() => {
    if (isAuthenticated && accountCulture && i18n.language !== accountCulture) {
      void i18n.changeLanguage(accountCulture)
    }
  }, [isAuthenticated, accountCulture, i18n])

  if (session.isLoading || !session.data) {
    return (
      <Layout>
        <p>{t('loading')}</p>
      </Layout>
    )
  }

  const { bootstrap_required, authenticated, user } = session.data
  // Usage exprès de l'union : le routage ouvre une page, où l'on peut ensuite changer d'espace ;
  // chaque écran d'un espace relit ses droits par `useSpaceCapabilities`.
  const caps = sessionCapabilities(session.data)
  // Un utilisateur authentifié mais sans la capacité est renvoyé à l'accueil ;
  // la vraie protection est côté serveur (403). Le routage ne fait que masquer.
  // Plusieurs capacités : une seule suffit.
  const gate = (capability: string | string[], element: ReactElement) =>
    !authenticated ? (
      <ToLogin />
    ) : (Array.isArray(capability) ? capability : [capability]).some((c) => caps.includes(c)) ? (
      element
    ) : (
      <Navigate to="/" replace />
    )
  // Pages de gouvernance remontées à chaque changement d'espace ou de branche (ticket d0ed537b).
  const governance = (page: ReactElement) => gate('governance:read', <GovernanceRemount>{page}</GovernanceRemount>)

  return (
    <Layout>
      <ErrorBoundary resetKey={pathname}>
        <Routes>
          <Route path="/status" element={<StatusPage />} />
          {/* Licences des composants embarqués (ticket d66ecb98) : publique, comme les licences elles-mêmes. */}
          <Route path="/licences" element={<LicencesPage />} />
          {/* À propos (Gael, 07/12/2026) : publique, comme les Licences. */}
          <Route path="/a-propos" element={<AboutPage />} />
          {/* Écrans d'avant la connexion (epic Inscription) : ouverts sans session. */}
          <Route path="/inscription" element={<SignupPage />} />
          <Route path="/inscription/confirmer" element={<SignupConfirmPage />} />
          <Route path="/mot-de-passe/oublie" element={<ForgotPasswordPage />} />
          <Route path="/mot-de-passe/nouveau" element={<ResetPasswordPage />} />
          <Route
            path="/setup"
            element={bootstrap_required ? <SetupPage /> : <Navigate to="/" replace />}
          />
          <Route
            path="/login"
            element={
              bootstrap_required ? (
                <Navigate to="/setup" replace />
              ) : authenticated ? (
                <AfterLogin />
              ) : (
                <LoginPage />
              )
            }
          />
          <Route
            path="/"
            element={
              bootstrap_required ? (
                <Navigate to="/setup" replace />
              ) : !authenticated || !user ? (
                <Navigate to="/login" replace />
              ) : (
                // Première entrée (ticket def81316) : la page de bienvenue, une seule fois.
                <WelcomeGate>
                  <HomePage user={user} capabilities={caps} />
                </WelcomeGate>
              )
            }
          />
          <Route path="/sources" element={gate('sources:read', <SourcesPage />)} />
          <Route path="/sources/:slug" element={gate('sources:read', <SourceDetailPage />)} />
          <Route path="/exploration-contrats" element={gate('sources:read', <ContractExplorerPage />)} />
          <Route path="/curation" element={gate('curation:read', <CurationPage />)} />
          <Route path="/historique" element={gate('audit:read', <HistoryPage />)} />
          <Route path="/parametres" element={<Navigate to="/reglages?section=parametres" replace />} />
          {/* Tous les réglages (04/12/2026) : chacun filtré par son droit sur la page ; les
              anciennes adresses de Paramètres, Serveur de mail, Inscriptions, Connecteurs OIDC
              et Clés d'API y mènent, réglage ouvert. */}
          <Route path="/reglages" element={authenticated ? <SettingsPage /> : <ToLogin />} />
          <Route path="/referentiels" element={gate('referentiels:read', <ReferentielsPage />)} />
          <Route path="/referentiels/:name" element={gate('referentiels:read', <ReferentielsPage />)} />
          <Route path="/referentiels/:name/parametrage" element={gate('referentiels:read', <ReferentielsPage />)} />
          <Route
            path="/referentiels/:name/imports/:importSlug/executions/:runId"
            element={gate('referentiels:read', <ReferentielImportRunPage />)}
          />
          <Route path="/cartographie" element={<Navigate to="/cartographie/objets" replace />} />
          <Route path="/cartographie/types" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/types/:slug" element={gate('cartographie:read', <CartoTypePage />)} />
          <Route
            path="/cartographie/types/:slug/imports/:importSlug/executions/:runId"
            element={gate('cartographie:read', <CartoImportRunPage />)}
          />
          <Route path="/cartographie/objets" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/objets/nouveau" element={gate('cartographie:read', <CartoObjectPage />)} />
          <Route path="/cartographie/objets/:type/:key" element={gate('cartographie:read', <CartoObjectPage />)} />
          <Route path="/cartographie/modeles" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/modeles/:slug" element={gate('cartographie:read', <CartoModelPage />)} />
          {/* Diagrammes de séquence (epic « Cartographie — diagrammes de séquence »). */}
          <Route path="/cartographie/sequences" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/sequences/:key" element={gate('cartographie:read', <CartoSequencePage />)} />
          <Route path="/cartographie/processus" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/processus/:key" element={gate('cartographie:read', <CartoProcessPage />)} />
          <Route path="/cartographie/decisions" element={gate('cartographie:read', <CartographiePage />)} />
          <Route path="/cartographie/decisions/:key" element={gate('cartographie:read', <CartoDecisionPage />)} />
          {/* Ticket 78636c31 : réservé à qui modifie la cartographie (l'API refuse les autres). */}
          <Route path="/cartographie/personnalisation-dmn" element={gate('cartographie:write', <DmnSettingsPage />)} />
          {/* Catalogue d'icônes des séquences (feature 2299a04a) : se consulte avec « lire » ; écrire
              demande « modifier », contrôlé par l'écran et par l'API. */}
          <Route path="/cartographie/icones-sequences" element={gate('cartographie:read', <SequenceIconsPage />)} />
          {/* Page « Liaisons » : relations permises et existantes entre les types (ticket 12fd37ad). */}
          <Route path="/cartographie/liaisons" element={gate('cartographie:read', <CartoLiaisonsPage />)} />
          {/* Espace Contrats (epic « Contrats », tickets 872a2cd7 et 68127c0e). */}
          <Route path="/contrats" element={gate('contrats:read', <ContratsPage />)} />
          <Route path="/contrats/domaines/:domain" element={gate('contrats:read', <ContratsPage />)} />
          <Route path="/contrats/:key" element={gate('contrats:read', <ContratPage />)} />
          {/* Définitions d'entreprise, le glossaire métier (epic b4ec4298, ticket 2b3be079). */}
          <Route path="/definitions" element={gate('definitions:read', <DefinitionsPage />)} />
          <Route path="/definitions/nouvelle" element={gate('definitions:read', <DefinitionPage />)} />
          <Route path="/definitions/:key" element={gate('definitions:read', <DefinitionPage />)} />
          <Route path="/documentation" element={gate('documentation:read', <DocumentationPage />)} />
          {/* Menu « Thèmes » (epic « Thèmes », ticket eae7f3df) : la liste, puis l'écran d'un thème. */}
          <Route path="/themes" element={gate('themes:read', <ThemesPage />)} />
          <Route path="/themes/:slug" element={gate('themes:read', <ThemePage />)} />
          <Route path="/domaines" element={gate('curation:read', <DomainsPage />)} />
          <Route path="/domaines/:name" element={gate('curation:read', <DomainPage />)} />
          <Route path="/secrets" element={gate('secrets:read', <SecretsPage />)} />
          <Route path="/serveur-mail" element={<Navigate to="/reglages?section=serveur-mail" replace />} />
          <Route path="/compagnons" element={gate('companions:read', <CompanionsPage />)} />
          <Route path="/inscriptions" element={<Navigate to="/reglages?section=inscriptions" replace />} />
          <Route path="/oidc/connectors" element={<Navigate to="/reglages?section=oidc" replace />} />
          <Route path="/forges" element={gate('connections:read', <ForgesPage />)} />
          <Route path="/parsing" element={gate('parsing:read', <ParsingPluginsPage />)} />
          {/* Contrats d'import, menu Réglages (ticket 7b164d3f) : droits des imports. */}
          <Route path={IMPORT_CONTRACTS_PATH} element={gate(IMPORT_CONTRACTS_READ, <ImportContractsPage />)} />
          <Route path="/spaces" element={gate('spaces:read', <SpacesPage />)} />
          <Route path="/spaces/:spaceId" element={gate('spaces:read', <SpaceDetailPage />)} />
          <Route
            path="/spaces/:spaceId/branches/:branchId/publish"
            element={gate('spaces:read', <PublishPage />)}
          />
          <Route
            path="/spaces/:spaceId/branches/:branchId/changes"
            // L'écran « Modifications » est entré dans la publication (ticket 173c6ed6).
            element={<ChangesToPublish />}
          />
          <Route path="/governance/tags" element={governance(<GovernanceTagsPage />)} />
          <Route
            path="/governance/tag-rules"
            element={governance(<GovernanceTagRulesPage />)}
          />
          <Route
            path="/governance/relation-profiles"
            element={governance(<GovernanceRelationProfilesPage />)}
          />
          <Route
            path="/governance/classification-rules"
            element={governance(<GovernanceClassificationRulesPage />)}
          />
          <Route
            path="/governance/certifications"
            element={governance(<GovernanceCertificationsPage />)}
          />
          <Route
            path="/governance/classifications"
            element={governance(<GovernanceClassificationsPage />)}
          />
          <Route
            path="/governance/invalid-values"
            element={governance(<GovernanceInvalidValuesPage />)}
          />
          <Route path="/profiles" element={gate('profiles:read', <ProfilesPage />)} />
          <Route path="/teams" element={gate('users:read', <TeamsPage />)} />
          <Route path="/users" element={gate('users:read', <UsersPage />)} />
          <Route path="/agent-profiles" element={gate('agent_profiles:read', <AgentProfilesPage />)} />
          <Route path="/api-keys" element={<Navigate to="/reglages?section=api-keys" replace />} />
          <Route
            path="/oauth/consent"
            element={
              bootstrap_required ? (
                <Navigate to="/setup" replace />
              ) : (
                <RequireLogin authenticated={Boolean(authenticated)}>
                  <ConsentPage />
                </RequireLogin>
              )
            }
          />
          <Route
            path="/agent-connections"
            element={
              <RequireLogin authenticated={Boolean(authenticated)}>
                <AgentConnectionsPage
                  canSeeAll={caps.includes('agent_connections:read')}
                  canRevokeAll={caps.includes('agent_connections:write')}
                />
              </RequireLogin>
            }
          />
          {/* « Mes remarques » (epic « Remarques », ticket 4) : les remarques où l'on est tagué. */}
          <Route path={MY_REMARKS_PATH} element={gate('remarks:use', <MyRemarksPage />)} />
          {/* « Mes secrets » (ticket 8b109524) : page personnelle, sans capacité. */}
          <Route
            path="/mes-secrets"
            element={
              <RequireLogin authenticated={Boolean(authenticated)}>
                <MySecretsPage />
              </RequireLogin>
            }
          />
          {/* Personnalisation du compagnon (epic « Compagnons — lot 2 », ticket 89ec7140) :
              page personnelle, à côté de « Mes connexions agents ». Aucun droit exigé. */}
          <Route
            path={COMPANION_PERSONALIZATION_PATH}
            element={
              <RequireLogin authenticated={Boolean(authenticated)}>
                <CompanionPersonalizationPage />
              </RequireLogin>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </ErrorBoundary>
    </Layout>
  )
}
