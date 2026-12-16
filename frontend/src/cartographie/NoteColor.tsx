import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ArchimateNoteColor } from './urbanArchimate'

// La couleur de fond d'une note, dans l'inspecteur du modèle (epic 4ce37664, ticket b7963f48).
// Gael, 16/12/2026 : « la possibilité de choisir la couleur de fond des notes », dans une
// palette courte. La palette est celle du composant `urban-archimate` (0.17.0,
// `getNoteColors`) : jamais recopiée ici, une teinte qu'il ajoute apparaît seule, avec ses
// libellés fr et en. Le choix part tout de suite au dessin (`setNoteColor`, une étape
// d'annulation, `changed`) et attend « Enregistrer » comme le reste du dessin.

/** Ce que l'inspecteur reçoit pour la note sélectionnée. */
export interface NoteColorControls {
  /** La palette du composant, dans son ordre ; vide : version sans couleur de note. */
  palette: ArchimateNoteColor[]
  /** Le choix modifiable (droit de modifier le modèle). */
  canEdit: boolean
  /** La couleur de la note (`viewElementId`), relue dans le composant ; null : par défaut. */
  colorOf: (noteId: string) => string | null
  setColor: (noteId: string, color: string | null) => void
}

/** Le nom d'une teinte dans la langue de l'écran (le composant en donne deux). */
function hueName(color: ArchimateNoteColor, language: string): string {
  return language.toLowerCase().startsWith('en') ? color.libelle.en : color.libelle.fr
}

export function NoteColorInspector({ noteId, controls }: { noteId: string; controls: NoteColorControls }) {
  const { t, i18n } = useTranslation()
  // Après un choix, la ligne se relit dans le composant : le compteur fait redessiner.
  const [, setRead] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const written = controls.colorOf(noteId)
  // Piège 2 : une valeur que la palette ne connaît pas (modèle venu d'ailleurs) se montre
  // « Par défaut », comme le composant la dessine, sans être réécrite tant que la personne
  // ne choisit rien (le composant la rend telle quelle à `save()`).
  const current = controls.palette.find((color) => color.id === written) ?? null
  const choose = (color: string | null) => {
    // La même teinte : rien. « Par défaut » sur une valeur inconnue est, lui, un choix.
    if (color === written) return
    try {
      controls.setColor(noteId, color)
      setError(null)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e))
    }
    setRead((n) => n + 1)
  }
  const swatches: { id: string | null; name: string; fill?: string }[] = [
    { id: null, name: t('cartoNoteColorDefault') },
    ...controls.palette.map((color) => ({ id: color.id, name: hueName(color, i18n.language), fill: color.couleur })),
  ]
  return (
    <section className="stack pg-inspector-panel" aria-label={t('cartoNote')}>
      <div className="pg-head">
        <h3 className="pg-head-title">{t('cartoNote')}</h3>
      </div>
      <div className="stack carto-note-color">
        <span className="field-label" id={`note-color-${noteId}`}>
          {t('cartoNoteColor')}
        </span>
        {controls.canEdit ? (
          <div className="row carto-note-swatches" role="radiogroup" aria-labelledby={`note-color-${noteId}`}>
            {swatches.map((swatch) => {
              const checked = (current?.id ?? null) === swatch.id
              return (
                <button
                  key={swatch.id ?? ''}
                  type="button"
                  role="radio"
                  aria-checked={checked}
                  aria-label={swatch.name}
                  title={swatch.name}
                  className={`carto-note-swatch${swatch.fill ? '' : ' carto-note-swatch-default'}`}
                  style={swatch.fill ? { background: swatch.fill } : undefined}
                  onClick={() => choose(swatch.id)}
                />
              )
            })}
          </div>
        ) : null}
        <span className="row carto-note-current">
          {current ? <span className="carto-legend-dot" style={{ background: current.couleur }} aria-hidden="true" /> : null}
          {current ? hueName(current, i18n.language) : t('cartoNoteColorDefault')}
        </span>
      </div>
      {error ? (
        <p className="field-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  )
}
