import { useTranslation } from 'react-i18next'
import { api } from './apiClient'
import { useSession } from './hooks'
import { CULTURES, CULTURE_NAMES, type Culture, cultureOf, detectCulture } from './culture'

/**
 * Sélecteur de culture (ticket 27392178, à la place du choix de langue), sur toutes les
 * pages, y compris avant connexion. La culture donne la langue de l'interface et les
 * formats des nombres et des dates ; la changer s'applique immédiatement (i18next réagit
 * sans recharger) et le choix est mémorisé dans le navigateur. Une fois connecté, il est
 * AUSSI enregistré sur le compte, pour le retrouver ailleurs.
 */
export function CultureSelector() {
  const { t, i18n } = useTranslation()
  const session = useSession()
  const authenticated = session.data?.authenticated ?? false
  const current: Culture = cultureOf(i18n.language) ?? detectCulture()
  return (
    <label className="lang-select">
      <span>{t('culture')}</span>
      <select
        className="ctx-select"
        aria-label={t('culture')}
        value={current}
        onChange={(e) => {
          const culture = e.target.value as Culture
          void i18n.changeLanguage(culture)
          if (authenticated) {
            // Enregistrée sur le compte ; une saisie en cours n'est pas perdue.
            void api.setCulture(culture).catch(() => undefined)
          }
        }}
      >
        {CULTURES.map((culture) => (
          <option key={culture} value={culture} lang={culture}>
            {CULTURE_NAMES[culture]}
          </option>
        ))}
      </select>
    </label>
  )
}
