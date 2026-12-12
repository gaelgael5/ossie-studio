import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import { Combobox } from '../components/Combobox'
import type { ComboOption } from '../components/Combobox'

// Pièces communes aux fenêtres des onglets Processus (ticket 7e061c3e) et Décisions
// (ticket c5a78542) : la fenêtre simple et une ligne de vérification d'un fichier importé.

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const { t } = useTranslation()
  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        {children}
      </div>
    </div>
  )
}

export function Check({ state, children }: { state: 'ok' | 'warn' | 'ko'; children: React.ReactNode }) {
  const mark = { ok: '✓', warn: '!', ko: '✗' }[state]
  return (
    <li className={`carto-check carto-check-${state}`}>
      <span className="carto-check-mark" aria-hidden="true">
        {mark}
      </span>
      {children}
    </li>
  )
}

/** Un objet proposable comme objet détaillé : sa clé, sa référence `type/CLÉ`, son nom. */
export interface DetailChoice {
  key: string
  ref: string
  name: string
}

/**
 * Le choix de l'objet détaillé (processus métier d'un BPMN, objet d'un DMN ou d'une séquence).
 * Liste filtrable (Gael, 12/12/2026 : « sur la sélection du processus métier il faut un champ
 * filtre ») : un espace en compte des dizaines ; le filtre porte sur le nom et la clé.
 * « Aucun » n'est proposé qu'une fois un objet choisi, pour pouvoir le retirer : avant,
 * l'invite reste affichée. Aucun objet détaillable : le dire plutôt que « aucun pour
 * l'instant » (Gael, 01/12), pour qu'on comprenne qu'il faut d'abord un tel objet.
 */
export function DetailPicker({
  id,
  label,
  value,
  onChange,
  choices,
  chooseText,
  noChoiceText,
  hint,
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  choices: DetailChoice[]
  chooseText: string
  noChoiceText: string
  hint: string
}) {
  const { t } = useTranslation()
  const options: ComboOption[] = [
    ...(value ? [{ value: '', label: t('cartoDetailNone') }] : []),
    ...choices.map((c) => ({ value: c.ref, label: `${c.name} (${c.key})` })),
  ]
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <Combobox
        id={id}
        options={options}
        value={value}
        onChange={onChange}
        placeholder={choices.length === 0 ? noChoiceText : chooseText}
        filterPlaceholder={t('cartoDetailFilter')}
        emptyText={t('cartoDetailNoMatch')}
        moreText={(count) => t('cartoDetailMore', { count })}
        disabled={choices.length === 0}
      />
      <span className="field-hint">{hint}</span>
    </div>
  )
}
