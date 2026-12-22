import { useTranslation } from 'react-i18next'
import { useCompanion } from './CompanionProvider'

/** L'icône du compagnon : un robot dont la tête est une bulle de dialogue (choisi par
 *  Gael le 03/12/2026 parmi neuf propositions, « robot-bulle »). Elle suit la couleur du
 *  bouton (`currentColor`). */
export function RobotBubble({ className = 'topnav-companion-icon' }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <line x1="12" y1="2.6" x2="12" y2="4.6" />
      <path d="M7.5 4.6h9a4 4 0 0 1 4 4v5a4 4 0 0 1-4 4h-4.2L8 21v-3.4h-.5a4 4 0 0 1-4-4v-5a4 4 0 0 1 4-4z" />
      <circle cx="9.4" cy="10.8" r="1.3" fill="currentColor" stroke="none" />
      <circle cx="14.6" cy="10.8" r="1.3" fill="currentColor" stroke="none" />
      <path d="M10 14c1.2.8 2.8.8 4 0" />
    </svg>
  )
}

/** Bouton de l'en-tête qui ouvre et ferme le volet ; absent sans compagnon accepté.
 *  L'icône remplace le texte « Compagnon », qui reste le nom du bouton (lecteurs
 *  d'écran) ; l'info-bulle dit toujours ce que fait un clic. */
export function CompanionToggle() {
  const { t } = useTranslation()
  const companion = useCompanion()
  if (!companion?.companion) return null
  const { setOpen } = companion
  // Le volet ouvert sur un autre onglet (les remarques) : un clic montre le compagnon.
  const open = companion.open && companion.tab === 'companion'
  return (
    <button
      type="button"
      className={`topnav-companion${open ? ' active' : ''}`}
      aria-pressed={open}
      aria-label={t('companionButton')}
      title={t(open ? 'companionHide' : 'companionShow', { label: companion.companion.label })}
      onClick={() => (open ? setOpen(false) : companion.showTab('companion'))}
    >
      <RobotBubble />
      {companion.awaiting ? (
        <span className="topnav-badge" aria-label={t('companionAwaiting')}>
          !
        </span>
      ) : null}
    </button>
  )
}
