import { useTranslation } from 'react-i18next'
import { useCompanion } from './CompanionProvider'

/** Bouton de l'en-tête qui ouvre et ferme le volet ; absent sans compagnon accepté. */
export function CompanionToggle() {
  const { t } = useTranslation()
  const companion = useCompanion()
  if (!companion?.companion) return null
  const { open, setOpen } = companion
  return (
    <button
      type="button"
      className={`topnav-companion${open ? ' active' : ''}`}
      aria-pressed={open}
      title={t(open ? 'companionHide' : 'companionShow', { label: companion.companion.label })}
      onClick={() => setOpen(!open)}
    >
      {t('companionButton')}
      {companion.awaiting ? (
        <span className="topnav-badge" aria-label={t('companionAwaiting')}>
          !
        </span>
      ) : null}
    </button>
  )
}
