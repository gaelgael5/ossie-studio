import { useTranslation } from 'react-i18next'

// Avis des écrans d'édition de processus, décision et séquence (décision de Gael du
// 9 décembre 2026, ticket 8e1b1bc0) : le diagramme a changé côté serveur pendant que la
// personne a des modifications non enregistrées. Son dessin est gardé ; elle peut recharger
// la version du serveur, ce qui abandonne ses modifications — d'où la confirmation, comme
// les autres abandons de l'application (`window.confirm`).

interface Props {
  /** `changedElsewhere` de `useEditorContent`. */
  show: boolean
  /** `reload` de `useEditorContent`, appelé une fois la confirmation donnée. */
  onReload: () => void
}

export function ChangedElsewhereNotice({ show, onReload }: Props) {
  const { t } = useTranslation()
  if (!show) return null
  return (
    <div className="carto-model-warn stack" role="alert">
      <strong>{t('diagramChangedElsewhere')}</strong>
      <span className="small">{t('diagramChangedElsewhereHint')}</span>
      <div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            if (window.confirm(t('diagramReloadConfirm'))) onReload()
          }}
        >
          {t('diagramReloadServer')}
        </button>
      </div>
    </div>
  )
}
