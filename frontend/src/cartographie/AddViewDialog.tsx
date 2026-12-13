import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import { ViewpointPicker } from './ViewpointPicker'
import type { ViewpointOption } from './ViewpointPicker'
import type { ArchimateNewView } from './urbanArchimate'

// Le « + » des onglets d'un modèle (délégué `addView`, urban-archimate 0.12.0). Gael
// (12/12/2026) : « quand je crée une nouvelle vue, le point de vue n'est pas la même liste
// déroulante que l'on a sur la création de document ». Même `ViewpointPicker`, même liste
// (`catalog.viewpoints`) que « Nouveau modèle » : une seconde liste tenue à part finirait
// par diverger, et le champ libre du composant laissait taper un point de vue inconnu.

export function AddViewDialog({
  viewpoints,
  onResolve,
}: {
  viewpoints: ViewpointOption[]
  /** La vue demandée, ou `null` : rien n'est ajouté. */
  onResolve: (view: ArchimateNewView | null) => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState('')
  const [viewpoint, setViewpoint] = useState('')
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onResolve(null)
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onResolve])
  const nameMissing = !name.trim()
  const submit = () => {
    if (nameMissing) return
    onResolve(viewpoint ? { nom: name.trim(), pointDeVue: viewpoint } : { nom: name.trim() })
  }
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('cartoAddViewTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <div className="row modal-head">
          <h2>{t('cartoAddViewTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={() => onResolve(null)} />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-add-view-name">
            {t('cartoAddViewName')}
          </label>
          <input
            id="carto-add-view-name"
            className="input"
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="field carto-model-viewpoint">
          <span className="field-label">{t('cartoModelViewpoint')}</span>
          <ViewpointPicker value={viewpoint} options={viewpoints} onChange={setViewpoint} />
        </div>
        <div className="row modal-foot">
          <button type="submit" className="btn btn-primary" disabled={nameMissing}>
            {t('cartoAddViewSubmit')}
          </button>
          <button type="button" className="btn" onClick={() => onResolve(null)}>
            {t('cancel')}
          </button>
        </div>
      </form>
    </div>
  )
}
