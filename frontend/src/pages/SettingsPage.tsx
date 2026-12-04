import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { sessionCapabilities } from '../apiClient'
import { PageHeader } from '../components/PageHeader'
import { SETTINGS_GROUPS, SETTINGS_NAV } from '../components/settingsNav'
import { useSession } from '../hooks'

// Page « Réglages » : tous les éléments de paramétrage, rangés par rubrique (Gael,
// 04/12/2026 : « Enlève le menu Réglages. Le lien est désormais présent dans le menu de
// l'utilisateur. Ça amène sur une page de paramétrage qui contiendra tous les items de
// paramétrage »). Chacun n'apparaît qu'à qui a le droit de le lire ; une rubrique vide
// n'apparaît pas. Les Licences sont ouvertes à tous : la page n'est jamais vide.

export function SettingsPage() {
  const { t } = useTranslation()
  const session = useSession()
  const caps = sessionCapabilities(session.data)
  const can = (capability?: string | string[]) =>
    !capability || (Array.isArray(capability) ? capability : [capability]).some((c) => caps.includes(c))
  const visible = SETTINGS_NAV.filter((item) => can(item.capability))

  return (
    <main>
      <PageHeader
        breadcrumb={<Link to="/">{t('home')}</Link>}
        title={t('navSettings')}
        subtitle={t('settingsHubSubtitle')}
      />
      <div className="page-body stack">
        {SETTINGS_GROUPS.map((group) => {
          const items = visible.filter((item) => item.group === group)
          if (items.length === 0) return null
          return (
            <section key={group} className="panel stack" aria-label={t(`settingsGroup_${group}`)}>
              <h2 className="carto-detail-title">{t(`settingsGroup_${group}`)}</h2>
              <ul className="settings-hub-list">
                {items.map((item) => (
                  <li key={item.key}>
                    <Link to={item.to} className="settings-hub-item">
                      <strong>{t(item.key)}</strong>
                      <span className="muted small">{t(`settingsHubDoc_${item.key}`, { defaultValue: '' })}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )
        })}
      </div>
    </main>
  )
}
