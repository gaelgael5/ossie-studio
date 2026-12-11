import { useTranslation } from 'react-i18next'
import { type RefModel, modelLabel, simpleProperties } from './modelRules'

// Le label du référentiel (ticket 16802124, Gael : « à côté de l'information qui
// identifie la clef dans le referentiel il en faut une autre pour identifier le
// Label »). À côté du panneau « Clé » ; enregistré avec le modèle (`x-label`). Les
// choix sont les propriétés de premier niveau simples (les seules que le serveur
// accepte), ou « Aucun » : la clé s'affiche alors comme avant. Une liste plutôt que le
// geste « Modifier » de la clé : un seul choix, sans ordre à régler.
export function LabelBar({ model, readOnly, onLabel }: { model: RefModel; readOnly: boolean; onLabel: (label: string | null) => void }) {
  const { t } = useTranslation()
  const label = modelLabel(model)
  const candidates = simpleProperties(model)
  // Un label écrit à la main hors des choix (YAML) reste affiché : le serveur et la
  // garde le signalent, la liste ne le fait pas disparaître en silence.
  const options = label !== null && !candidates.includes(label) ? [label, ...candidates] : candidates
  return (
    <section className="panel ref-key-bar" aria-label={t('refLabel')}>
      <div className="row">
        <label htmlFor="ref-label-property">
          <strong>{t('refLabel')}</strong>
        </label>
        <select
          id="ref-label-property"
          className="select"
          value={label ?? ''}
          disabled={readOnly}
          onChange={(e) => onLabel(e.target.value || null)}
        >
          <option value="">{t('refLabelNone')}</option>
          {options.map((property) => (
            <option key={property} value={property}>
              {property}
            </option>
          ))}
        </select>
      </div>
      <p className="field-hint">{t('refLabelHelp')}</p>
    </section>
  )
}
