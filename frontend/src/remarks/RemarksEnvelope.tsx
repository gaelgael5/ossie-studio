import { useTranslation } from 'react-i18next'

/** La petite enveloppe à côté de l'adresse e-mail du menu utilisateur (epic « Remarques »,
 * ticket 4) : au moins une remarque où l'on est tagué n'a pas été lue depuis son dernier
 * message. Rien à zéro. Un indicateur dans l'application, jamais un envoi d'e-mail. */
export function RemarksEnvelope({ count }: { count: number }) {
  const { t } = useTranslation()
  if (count <= 0) return null
  const label = t('remarksUnreadBadge', { count })
  return (
    <span className="topnav-envelope" role="img" aria-label={label} title={label}>
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        focusable="false"
      >
        <rect x="3" y="5" width="18" height="14" rx="2" />
        <path d="M3.5 6.5 12 13l8.5-6.5" />
      </svg>
    </span>
  )
}
