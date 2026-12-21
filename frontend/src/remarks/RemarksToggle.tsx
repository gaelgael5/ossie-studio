import { useTranslation } from 'react-i18next'
import { useCompanion } from '../companion/CompanionProvider'
import { RemarkIcon } from './RemarksPanel'
import { useRemarks } from './RemarksProvider'

/** Bouton de l'en-tête qui ouvre le volet droit sur l'onglet « Remarques » (epic
 * « Remarques », ticket 1) ; absent sans le droit dans l'espace regardé. */
export function RemarksToggle() {
  const { t } = useTranslation()
  const companion = useCompanion()
  const remarks = useRemarks()
  if (!companion || !remarks?.available) return null
  const shown = companion.open && companion.tab === 'remarks'
  return (
    <button
      type="button"
      className={`topnav-companion${shown ? ' active' : ''}`}
      aria-pressed={shown}
      aria-label={t('remarksButton')}
      title={t(shown ? 'remarksHide' : 'remarksShow')}
      onClick={() => (shown ? companion.setOpen(false) : companion.showTab('remarks'))}
    >
      <RemarkIcon />
    </button>
  )
}
