import { useEffect, useRef, type ReactElement } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { sessionCapabilities } from '../apiClient'
import { EmbeddedPageContext, PageHeader } from '../components/PageHeader'
import {
  SETTINGS_GROUPS,
  SETTINGS_NAV,
  SETTINGS_PATH,
  settingsSectionPath,
  type SettingsItem,
} from '../components/settingsNav'
import { useSession } from '../hooks'
import { ApiKeysPage } from './ApiKeysPage'
import { CompanionJournalPage } from './CompanionJournalPage'
import { ConnectorsPage } from './ConnectorsPage'
import { MailServerPage } from './MailServerPage'
import { ParametersPage } from './ParametersPage'
import { ParsingProfilesPage } from './ParsingProfilesPage'
import { ExportThemePage } from './ExportThemePage'
import { ColorStylesPage } from './ColorStylesPage'
import { SignupSettingsPage } from './SignupSettingsPage'
import { DefinitionModelSection } from '../definitions/DefinitionModelSection'
import { DefinitionCulturesSection } from '../definitions/DefinitionCulturesSection'
import { ContractViewsSection } from '../contrats/ContractViewsSection'
import { BackupSection } from './BackupSection'
import { SpaceRemarksSection } from '../remarks/SpaceRemarksSection'

// Page « Réglages » : tous les éléments de paramétrage, rangés par rubrique (Gael,
// 04/12/2026 : « Enlève le menu Réglages. Le lien est désormais présent dans le menu de
// l'utilisateur. Ça amène sur une page de paramétrage qui contiendra tous les items de
// paramétrage »). Chacun n'apparaît qu'à qui a le droit de le lire ; une rubrique vide
// n'apparaît pas. Historique et Licences n'en sont pas : bloc « À propos » du menu de
// l'utilisateur.
//
// Puis (même jour) : « quand je clique sur Paramètres je voudrais que les paramètres
// s'affichent en dessous ; pareil pour Inscriptions et Serveur de mail, Connecteurs
// OIDC, Clés d'API. Les autres liens qui pointent vers une autre page doivent être
// repérables par un logo sur la vignette. » Le réglage ouvert est dans l'adresse
// (`?section=`) : il survit au rechargement et le bouton « Précédent » le referme.

const SECTIONS: Record<string, () => ReactElement> = {
  parametres: () => <ParametersPage />,
  'serveur-mail': () => <MailServerPage />,
  inscriptions: () => <SignupSettingsPage />,
  oidc: () => <ConnectorsPage />,
  'api-keys': () => <ApiKeysPage />,
  'profils-parsing': () => <ParsingProfilesPage />,
  'styles-couleur': () => <ColorStylesPage />,
  'couleurs-exports': () => <ExportThemePage />,
  'journal-compagnon': () => <CompanionJournalPage />,
  definitions: () => <DefinitionModelSection />,
  cultures: () => <DefinitionCulturesSection />,
  'vues-contrats': () => <ContractViewsSection />,
  sauvegarde: () => <BackupSection />,
  remarques: () => <SpaceRemarksSection />,
}

export function SettingsPage() {
  const { t } = useTranslation()
  const session = useSession()
  const [params] = useSearchParams()
  // Usage exprès de l'union : le hub des réglages est une entrée de menu (certains réglages
  // se lisent par une capacité d'espace) ; chaque réglage relit ses propres droits.
  const caps = sessionCapabilities(session.data)
  const can = (capability?: string | string[]) =>
    !capability || (Array.isArray(capability) ? capability : [capability]).some((c) => caps.includes(c))
  const visible = SETTINGS_NAV.filter((item) => can(item.capability))
  // Un réglage demandé sans le droit de le lire n'est pas ouvert (le serveur refuserait).
  const opened = visible.find((item) => item.section && item.section === params.get('section'))

  return (
    <main>
      <PageHeader
        breadcrumb={<Link to="/">{t('home')}</Link>}
        title={t('navSettings')}
        subtitle={t('settingsHubSubtitle')}
      />
      <div className="page-body stack">
        {visible.length === 0 ? <div className="empty-note">{t('settingsHubEmpty')}</div> : null}
        {SETTINGS_GROUPS.map((group) => {
          const items = visible.filter((item) => item.group === group)
          if (items.length === 0) return null
          return (
            <section key={group} className="panel stack" aria-label={t(`settingsGroup_${group}`)}>
              <h2 className="carto-detail-title">{t(`settingsGroup_${group}`)}</h2>
              <ul className="settings-hub-list">
                {items.map((item) => (
                  <li key={item.key}>
                    <SettingsTile item={item} opened={item === opened} />
                  </li>
                ))}
              </ul>
              {opened && opened.group === group && opened.section ? (
                <OpenedSection key={opened.section} item={opened} />
              ) : null}
            </section>
          )
        })}
      </div>
    </main>
  )
}

function SettingsTile({ item, opened }: { item: SettingsItem; opened: boolean }) {
  const { t } = useTranslation()
  const doc = t(`settingsHubDoc_${item.key}`, { defaultValue: '' })
  if (item.section) {
    // Ouvert en place ; un second clic le referme.
    return (
      <Link
        to={opened ? SETTINGS_PATH : settingsSectionPath(item.section)}
        className={`settings-hub-item${opened ? ' settings-hub-item-open' : ''}`}
        aria-current={opened ? 'true' : undefined}
        aria-expanded={opened}
      >
        <strong>{t(item.key)}</strong>
        <span className="muted small">{doc}</span>
      </Link>
    )
  }
  return (
    <Link to={item.to} className="settings-hub-item">
      <strong className="settings-hub-item-head">
        {t(item.key)}
        {/* Mène à une autre page : repérable d'un coup d'œil (Gael, 04/12/2026). */}
        <span className="settings-hub-page-icon" role="img" aria-label={t('settingsHubOtherPage')} title={t('settingsHubOtherPage')}>
          ↗
        </span>
      </strong>
      <span className="muted small">{doc}</span>
    </Link>
  )
}

function OpenedSection({ item }: { item: SettingsItem }) {
  const { t } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // `scrollIntoView` manque dans certains environnements (tests) : sans lui, rien.
    ref.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [])
  const render = item.section ? SECTIONS[item.section] : undefined
  if (!render) return null
  return (
    <div ref={ref} className="settings-hub-opened" role="region" aria-label={t(item.key)}>
      <EmbeddedPageContext.Provider value={true}>{render()}</EmbeddedPageContext.Provider>
    </div>
  )
}
