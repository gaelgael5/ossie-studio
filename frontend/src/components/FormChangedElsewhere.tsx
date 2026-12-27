import { useTranslation } from 'react-i18next'

// L'avis d'un formulaire dont la valeur enregistrée a changé ailleurs (compagnon, autre
// onglet) pendant que la personne la modifiait (cause commune n° 4, `formEdits.ts`). Sa
// saisie est gardée ; « Recharger » l'abandonne et montre la version enregistrée. Même forme
// que l'avis de la page d'un type et de la fiche d'un objet ; le texte est celui de l'écran.

export function FormChangedElsewhere({ show, message, onReload }: { show: boolean; message: string; onReload: () => void }) {
  const { t } = useTranslation()
  if (!show) return null
  return (
    <div className="notice row" role="status">
      <span>{message}</span>
      <button type="button" className="btn btn-sm" onClick={onReload}>
        {t('cartoTypeReload')}
      </button>
    </div>
  )
}
