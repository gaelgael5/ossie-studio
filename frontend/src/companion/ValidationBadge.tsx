import { useTranslation } from 'react-i18next'

// Vignette d'une proposition faite à l'administrateur (epic « Compagnons — lot 2 » ;
// Gael : « Il faut une vignette en attente de validation de l'admin »). Une seule
// signalétique pour les skills proposées (ticket e79a0079) et les MCP proposés (ticket
// e1c4c9ae) : les deux écrans l'utilisent telle quelle, sans la copier.
//
// Une proposition validée est publique comme les autres : elle ne porte pas de vignette.

export type ValidationStatus = 'pending' | 'validated' | 'refused'

export function ValidationBadge({ status }: { status: ValidationStatus }) {
  const { t } = useTranslation()
  if (status === 'pending') return <span className="badge badge-warn">{t('companionValidationPending')}</span>
  if (status === 'refused') return <span className="badge badge-danger">{t('companionValidationRefused')}</span>
  return null
}
