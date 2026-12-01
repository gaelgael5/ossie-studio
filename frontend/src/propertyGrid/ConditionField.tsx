import { Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { lazyChunk } from '../lazyChunk'
import type { PropertySettings } from './valueKinds'

// La condition d'affichage d'une propriété (epic « Property grid - Affichage conditionnel
// d'une propriété », ticket 10b654fa). Gael (01/12/2026) : « une expression JSLT qui
// accède à tout l'objet ». Réglée dans l'Inspecteur commun (types de la cartographie,
// modèles des référentiels), stockée dans `proprietes.<propriété>.condition` du fichier
// d'extension du schéma, enregistrée avec lui. Vide : toujours affichée.
//
// L'expression reçoit l'objet tel que le montre la grille : ses propriétés à la racine
// (`$.statut`), et pour un objet de la cartographie `$.cle`, `$.nom`, `$.documentation` —
// la même entrée que les liens par gabarit. Résultat vrai : affichée ; faux, `null` ou
// absent : cachée.

const JsltEditor = lazyChunk(() => import('../imports/JsltEditor'))

/** Les objets proposés à « Tester sur » (absents : en cours de chargement), et l'objet
 *  tel que le voit la grille pour l'un d'eux. */
export interface ConditionTargets {
  options: { id: string; label: string }[] | undefined
  recordOf: (id: string) => Promise<Record<string, unknown>>
}

/** L'expression d'une entrée de réglages ('' : aucune). */
export function conditionOf(entry: PropertySettings | undefined): string {
  const value = entry?.condition
  return typeof value === 'string' ? value : ''
}

/** Les champs qu'une expression cite : la racine de chacun de ses chemins `$.champ`. */
export function citedFields(expression: string): string[] {
  return [...new Set([...expression.matchAll(/\$\.([A-Za-z_][A-Za-z0-9_-]*)/g)].map((m) => m[1]))]
}

/** Les conditions qui citent un champ absent du schéma (une propriété renommée ou
 *  retirée : son nom n'est pas réécrit dans les expressions) ; `fields` : les champs
 *  qu'une condition peut citer. */
export function staleCitations(
  settings: Record<string, PropertySettings> | undefined,
  fields: string[],
): { property: string; cited: string[] }[] {
  const known = new Set(fields)
  return Object.entries(settings ?? {})
    .map(([property, entry]) => ({ property, cited: citedFields(conditionOf(entry)).filter((f) => !known.has(f)) }))
    .filter((s) => s.cited.length > 0)
}

type TestResult = { state: 'idle' | 'running' } | { state: 'shown' | 'hidden' } | { state: 'error'; message: string }

export function ConditionField({
  value,
  saved,
  required,
  hiddenInSheets,
  readOnly,
  targets,
  onChange,
}: {
  /** L'expression en mémoire et l'enregistrée ('' : aucune). */
  value: string
  saved: string
  /** Propriété obligatoire : toujours affichée, pas de condition. */
  required: boolean
  /** Propriété masquée dans les fiches (cartographie) : le masquage l'emporte. */
  hiddenInSheets?: boolean
  readOnly: boolean
  targets?: ConditionTargets
  /** La nouvelle expression ; undefined : retirée. */
  onChange: (next: string | undefined) => void
}) {
  const { t } = useTranslation()
  const [target, setTarget] = useState('')
  const [result, setResult] = useState<TestResult>({ state: 'idle' })
  const modified = value !== saved
  const blocked = required && !value
  const test = async () => {
    if (!targets || !target || !value.trim()) return
    setResult({ state: 'running' })
    try {
      const record = await targets.recordOf(target)
      const answer = await api.testCondition(value, record)
      setResult(answer.erreur !== null ? { state: 'error', message: answer.erreur } : { state: answer.affichee ? 'shown' : 'hidden' })
    } catch (error) {
      setResult({ state: 'error', message: errorMessages(t, error).join(' ') })
    }
  }
  return (
    <div className={`pg-row${modified ? ' modified' : ''}`} data-testid="pg-row-condition">
      <span className="pg-name">{t('pgInspLabel_condition')}</span>
      <span className="pg-help">{t('pgInspHint_condition')}</span>
      <div className="pg-cell stack">
        <div className="carto-computed-editor">
          <Suspense fallback={<p className="muted">{t('loading')}</p>}>
            <JsltEditor
              value={value}
              onChange={(next) => {
                setResult({ state: 'idle' })
                onChange(next.trim() ? next : undefined)
              }}
              readOnly={readOnly || blocked}
              ariaLabel={t('pgConditionEditor')}
            />
          </Suspense>
        </div>
        {required ? (
          <span className={value ? 'text-danger small' : 'field-hint'}>{t(value ? 'pgConditionRequired' : 'pgConditionRequiredHint')}</span>
        ) : null}
        {hiddenInSheets && value ? <span className="text-warn small">{t('pgConditionHidden')}</span> : null}
        {targets ? (
          <div className="row pg-condition-test">
            <select
              className="select"
              aria-label={t('pgConditionTestOn')}
              value={target}
              disabled={!targets.options}
              onChange={(e) => {
                setTarget(e.target.value)
                setResult({ state: 'idle' })
              }}
            >
              <option value="">{targets.options ? t('pgConditionTestPick') : t('loading')}</option>
              {(targets.options ?? []).map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </select>
            <button type="button" className="btn btn-sm" disabled={!target || !value.trim() || result.state === 'running'} onClick={() => void test()}>
              {t('pgConditionTest')}
            </button>
            <span role="status" className={result.state === 'error' ? 'text-danger small' : 'small'}>
              {result.state === 'shown'
                ? t('pgConditionShown')
                : result.state === 'hidden'
                  ? t('pgConditionHiddenResult')
                  : result.state === 'error'
                    ? result.message
                    : null}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  )
}
