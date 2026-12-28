import { useTranslation } from 'react-i18next'

// L'avis d'un formulaire dont le contenu a changé côté serveur pendant que la personne le
// modifiait (cause commune n° 4, ticket 83b95514 ; cause A de l'epic « Ne jamais perdre une
// saisie », ticket 05af6fbd) : ses modifications sont gardées, « Recharger » les abandonne.
// Même présentation que l'avis de la fiche d'un objet et de la page d'un type.

interface Props {
  /** Un champ modifié par la personne a aussi changé sur le serveur (`changedElsewhere`). */
  show: boolean
  /** « Recharger » : abandonne les modifications (`discard`). */
  onReload: () => void
  /** Le texte de l'avis ; par défaut celui des modèles et des réglages. */
  message?: string
}

export function EditsChangedElsewhere({ show, onReload, message }: Props) {
  const { t } = useTranslation()
  if (!show) return null
  return (
    <div className="notice row" role="status">
      <span>{message ?? t('formChangedElsewhere')}</span>
      <button type="button" className="btn btn-sm" onClick={onReload}>
        {t('cartoTypeReload')}
      </button>
    </div>
  )
}
