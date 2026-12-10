import { useTranslation } from 'react-i18next'
import { problemLabel } from './problemLine'
import type { FileProblem } from './problemLine'
import { normalizeTrigram, trigramProblem } from './trigram'
import type { TrigramHolder, TrigramProblem } from './trigram'

// Champ « Trigramme » (`_key`, ticket 77a0c330) de la création d'un objet, de sa fiche et de
// la fenêtre « + Relier… » : placé près de la clé, facultatif dans ce lot (le ticket 2 de
// l'epic 2908ef8e le rendra obligatoire). La saisie est envoyée telle quelle : le serveur la
// met en forme et la contrôle de nouveau (il fait foi, un autre brouillon a pu prendre le
// trigramme entre-temps).

/** Le champ du serveur qui porte le trigramme dans ses refus (`problems[].field`). */
export const TRIGRAM_FIELD = '_key'

export function TrigramField({
  id,
  value,
  onChange,
  readOnly,
  objects,
  ownRef,
  problems,
  saved = '',
}: {
  id: string
  value: string
  onChange: (value: string) => void
  readOnly: boolean
  /** Les objets déjà connus de l'écran, pour prévenir un doublon avant l'envoi. */
  objects: TrigramHolder[]
  /** L'objet modifié (sa fiche) : remettre son propre trigramme n'est pas un doublon. */
  ownRef: string | null
  /** Les refus du dernier envoi ; seuls ceux du trigramme sont montrés ici. */
  problems: FileProblem[]
  /** Le trigramme enregistré de l'objet ('' : aucun, ou création). */
  saved?: string
}) {
  const { t } = useTranslation()
  const local = readOnly ? null : screenProblem(value, objects, ownRef, saved)
  const server = problems.filter((p) => p.field === TRIGRAM_FIELD).map((p) => problemLabel(t, p) || p.code)
  const messages = local
    ? [
        local.kind === 'format'
          ? t('cartoTrigramFormat')
          : t('cartoTrigramTaken', { type: local.holder.type_title, key: local.holder.key, name: local.holder.name }),
      ]
    : server
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('cartoTrigram')}
      </label>
      <input
        id={id}
        className="input mono carto-trigram-input"
        value={value}
        readOnly={readOnly}
        placeholder={readOnly ? undefined : 'MDM'}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
      {messages.map((m) => (
        <span key={m} className="field-error">
          {m}
        </span>
      ))}
      {readOnly ? null : <span className="field-hint">{t('cartoTrigramHint')}</span>}
    </div>
  )
}

/** Ce que l'écran sait déjà du refus. Un doublon déjà là (deux brouillons publiés chacun de
 * leur côté) n'est refusé par le serveur que si le trigramme change : l'objet qui le porte
 * se modifie encore ; le dire ici griserait l'enregistrement à tort. */
function screenProblem(value: string, objects: TrigramHolder[], ownRef: string | null, saved: string): TrigramProblem | null {
  const problem = trigramProblem(value, objects, ownRef)
  return problem?.kind === 'taken' && saved !== '' && normalizeTrigram(value) === saved ? null : problem
}

/** Une saisie que l'écran sait déjà refusée : l'enregistrement reste grisé. */
export function trigramBlocks(value: string, objects: TrigramHolder[], ownRef: string | null, saved = ''): boolean {
  return screenProblem(value, objects, ownRef, saved) !== null
}
