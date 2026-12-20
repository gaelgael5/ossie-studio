import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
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

/** « Renommer… » au menu d'une vignette de diagramme (processus, décision, séquence ;
 * Gael, 20/12/2026) : le nom seul, la clé reste. Le bouton reste grisé tant que le nom est
 * vide ou inchangé ; Entrée valide. `rename` reçoit le nom sans ses espaces de bord. */
export function RenameDialog({
  title,
  name: current,
  rename,
  onDone,
  onClose,
}: {
  title: string
  name: string
  rename: (name: string) => Promise<unknown>
  /** Après l'écriture : rafraîchir les listes (la fenêtre se ferme ensuite). */
  onDone: () => Promise<unknown>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(current)
  const ready = name.trim() !== '' && name.trim() !== current
  const write = useMutation({
    mutationFn: () => rename(name.trim()),
    onSuccess: async () => {
      await onDone()
      onClose()
    },
  })
  return (
    <Dialog title={title} onClose={onClose}>
      <ErrorList messages={write.error ? errorMessages(t, write.error) : []} />
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (ready) write.mutate()
        }}
      >
        <div className="field">
          <label className="field-label" htmlFor="carto-diagram-rename">
            {t('cartoName')}
          </label>
          <input id="carto-diagram-rename" className="input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="submit" className="btn btn-primary" busy={write.isPending} busyText={t('cartoRenameBusy')} disabled={!ready}>
            {t('cartoRenameConfirm')}
          </BusyButton>
        </div>
      </form>
    </Dialog>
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
