import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import { htmlToMarkdown, looksLikeHtml, pasteMarkdown } from '../components/htmlToMarkdown'

// La description d'un processus BPMN ou d'une séquence (ticket 000d3a27 ; Gael, 16/12/2026 :
// « il faut que chaque diagramme puisse avoir sa description »). Rangée dans une fenêtre
// « Propriétés », comme celle d'un modèle : Gael (12/12/2026) l'y avait sortie pour « gagner
// de l'espace sur la vue de travail ». « Appliquer » ne l'écrit pas : elle part avec
// « Enregistrer », comme le dessin (un seul enregistrement, un seul commit du brouillon).
// Texte brut, jamais interprété.
//
// Une décision DMN n'en a pas besoin : la grille « Propriétés du modèle » d'Ossie montre déjà
// la `description` du `definitions`, écrite par le composant urban-dmn dans le XML.

/** La description affichée et ce qui reste à envoyer. */
export interface DiagramDescription {
  /** Ce que montre la fenêtre : la saisie appliquée, sinon celle du serveur. */
  value: string
  /** La saisie à envoyer avec l'enregistrement ; absente quand rien n'a été appliqué (ou
   *  qu'elle égale celle du serveur) : le fichier garde alors la sienne. */
  pending: string | undefined
  apply: (value: string) => void
  /** Au retour d'un enregistrement réussi : la saisie envoyée est désormais celle du serveur. */
  sent: (value: string | undefined) => void
}

export function useDiagramDescription(saved: string | undefined): DiagramDescription {
  // `null` : rien d'appliqué depuis la dernière lecture. On n'envoie que ce qui a été appliqué :
  // renvoyer à chaque enregistrement la lecture d'ouverture écraserait une description écrite
  // entre-temps par un agent, que l'enregistrement du dessin aurait gardée.
  const [edited, setEdited] = useState<string | null>(null)
  const current = saved ?? ''
  return {
    value: edited ?? current,
    pending: edited !== null && edited.trim() !== current ? edited.trim() : undefined,
    apply: (value) => setEdited(value),
    sent: (value) => setEdited((now) => (now !== null && now.trim() === value ? null : now)),
  }
}

export function DiagramPropertiesDialog({
  title,
  description,
  readOnly,
  onApply,
  onClose,
  children,
}: {
  title: string
  description: string
  readOnly: boolean
  onApply: (description: string) => void
  onClose: () => void
  /** Ce qui s'enregistre à part, tout de suite (les tags, ticket ee5256c9). */
  children?: ReactNode
}) {
  const { t } = useTranslation()
  const [value, setValue] = useState(description)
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
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel stack">
        <div className="row modal-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <div className="field">
          <label className="field-label" htmlFor="carto-diagram-props-description">
            {t('cartoDiagramDescription')}
          </label>
          <textarea
            id="carto-diagram-props-description"
            className="input"
            rows={5}
            value={value}
            readOnly={readOnly}
            placeholder={readOnly ? undefined : t('cartoDiagramDescriptionPlaceholder')}
            onChange={(e) => setValue(e.target.value)}
            // Une mise en page HTML collée devient du Markdown (Gael, 18/12/2026).
            onPaste={(e) => pasteMarkdown(e, setValue)}
          />
        </div>
        {/* Une description déjà collée avec ses balises (avant la conversion au collage) : la
            convertir d'un geste, jamais en silence. */}
        {!readOnly && looksLikeHtml(value) ? (
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setValue(htmlToMarkdown(value, { keepLines: true }))}>
              {t('markdownConvertHtml')}
            </button>
          </div>
        ) : null}
        {children}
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
                disabled={value.trim() === description.trim()}
                onClick={() => onApply(value.trim())}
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
