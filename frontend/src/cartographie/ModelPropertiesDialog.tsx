import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'

// Les propriétés modifiables d'un modèle ArchiMate : son nom et sa description. Gael
// (12/12/2026) : « ajoute un bouton en haut à côté de Aide pour éditer les propriétés que l'on
// peut modifier. ça permettra au passage de gagner de l'espace sur la vue de travail » : la
// description ne prend plus de place au-dessus du dessin. « Appliquer » ne les écrit pas tout
// de suite : elles partent avec « Enregistrer », comme le dessin (un seul enregistrement, un
// seul commit du brouillon ; un envoi séparé relirait le modèle sous un dessin non enregistré).
// La clé du modèle (`id`) et son fichier de règles ne se changent pas ici.

export interface ModelIdentity {
  name: string
  description: string
}

export function ModelPropertiesDialog({
  initial,
  readOnly,
  onApply,
  onClose,
}: {
  initial: ModelIdentity
  readOnly: boolean
  onApply: (identity: ModelIdentity) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  const nameMissing = !name.trim()
  const unchanged = name.trim() === initial.name && description.trim() === initial.description.trim()
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('cartoModelPropertiesTitle')} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{t('cartoModelPropertiesTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-model-props-name">
            {t('cartoModelLabel')}
          </label>
          <input
            id="carto-model-props-name"
            className="input"
            value={name}
            readOnly={readOnly}
            onChange={(e) => setName(e.target.value)}
          />
          {nameMissing && !readOnly ? <span className="field-error">{t('cartoModelNameRequired')}</span> : null}
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-model-props-description">
            {t('cartoModelDescription')}
          </label>
          <textarea
            id="carto-model-props-description"
            className="input"
            rows={5}
            value={description}
            readOnly={readOnly}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        {readOnly ? null : <span className="field-hint">{t('cartoModelPropertiesHint')}</span>}
        <div className="row modal-foot">
          {readOnly ? (
            <button type="button" className="btn" onClick={onClose}>
              {t('close')}
            </button>
          ) : (
            <>
              <button
                type="button"
                className="btn btn-primary"
                disabled={nameMissing || unchanged}
                onClick={() => onApply({ name: name.trim(), description: description.trim() })}
              >
                {t('cartoModelPropertiesApply')}
              </button>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancel')}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
