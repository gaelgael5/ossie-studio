import { Suspense, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoKeyPreview, CartoKeyRule } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { lazyChunk } from '../lazyChunk'

// Identifiant généré (epic d7de066e, ticket 7734ac1c). Gael veut des clés calculées pour
// certains types seulement : « activable à la demande parce qu'on ne pas le faire pour tout
// les objets ». Le réglage du Résumé : une case pour activer la règle, la formule (l'éditeur
// JSLT des imports, avec les fonctions `sequence`, `object` et `type`), et « Tester » sur un
// objet du type, par l'aperçu qui ne consomme aucun numéro. Il s'enregistre avec le type
// (section `identifiant` du fichier d'extension) ; une règle désactivée garde sa formule.

const JsltEditor = lazyChunk(() => import('../imports/JsltEditor'))

/** Le catalogue de l'éditeur : celui des imports, plus `sequence`, `object` et `type`. */
export const KEY_RULE_CATALOG = '/api/jslt-functions/identifiants'

export const NO_KEY_RULE: CartoKeyRule = { actif: false, formule: '' }

/**
 * La formule préremplie à la première activation (décision de Gael : « Par défaut nous le
 * mettrons, mais si l'utilisateur le décide il peut le retirer et changer le format d'une
 * clef ») : le trigramme du type, un tiret, le numéro du compteur sur cinq chiffres — pour
 * un type de trigramme FLX, compteur `flx`, clés FLX-00001, FLX-00002… Écrite dans la
 * grammaire d'urban-json 0.9.0 : `get(type(), "trigram")`, pas `type().trigram` ; `concat`
 * joint un tableau ; `slugify` met en minuscules, d'où `upper`. Sans trigramme, le compteur
 * prend le nom du type (le test dit alors qu'il manque le trigramme).
 */
export function defaultKeyFormula(trigram: string, slug: string): string {
  const counter = (trigram.trim() || slug).toLowerCase().replace(/[^a-z0-9-]/g, '')
  return `upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("${counter}"), 5, "0")])))`
}

export function sameKeyRule(a: CartoKeyRule, b: CartoKeyRule): boolean {
  return a.actif === b.actif && a.formule === b.formule
}

export function TypeKeyRule({
  spaceId,
  branchId,
  slug,
  trigram,
  value,
  onChange,
  readOnly,
  problems,
}: {
  spaceId: string
  branchId: string
  slug: string
  /** Le trigramme du type tel qu'il est saisi (formule par défaut). */
  trigram: string
  value: CartoKeyRule
  /** Null : le document du type ne se lit pas, le réglage attend. */
  onChange: ((next: CartoKeyRule) => void) | null
  readOnly: boolean
  /** Les refus de la formule (enregistrement refusé, ou formule écrite à la main). */
  problems: { code: string; detail: string }[]
}) {
  const { t } = useTranslation()
  const locked = readOnly || onChange === null
  // L'objet du test : un objet existant du type ('' : un objet vide du type).
  const [picked, setPicked] = useState('')
  // Même requête (et même cache) que la liste des objets du Résumé.
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  const mine = useMemo(
    () => (objects.data?.objects ?? []).filter((o) => o.type === slug).sort((a, b) => a.key.localeCompare(b.key)),
    [objects.data, slug],
  )
  const test = useMutation({
    mutationFn: (formula: string) =>
      api.previewCartoKeyRule(spaceId, branchId, slug, picked ? { formula, key: picked } : { formula }),
  })
  const toggle = (checked: boolean) => {
    if (!onChange) return
    // Première activation : la formule par défaut ; une formule saisie est retrouvée.
    const formule = checked && !value.formule.trim() ? defaultKeyFormula(trigram, slug) : value.formule
    onChange({ actif: checked, formule })
    test.reset()
  }
  const run = () => {
    if (value.formule.trim()) test.mutate(value.formule)
  }
  const shown = value.actif || value.formule !== ''
  return (
    <section className="panel stack carto-type-key-rule" aria-label={t('cartoKeyRuleTitle')}>
      <div className="carto-detail-title">{t('cartoKeyRuleTitle')}</div>
      {readOnly ? (
        // Sans le droit de modifier le type : l'état en texte, la formule en lecture seule.
        <p>
          {t('cartoKeyRuleActive')} : {t(value.actif ? 'yes' : 'no')}
        </p>
      ) : (
        <label className="row">
          <input type="checkbox" checked={value.actif} disabled={locked} onChange={(e) => toggle(e.target.checked)} />
          {t('cartoKeyRuleActive')}
        </label>
      )}
      <p className="muted small">{t('cartoKeyRuleHint')}</p>
      {shown ? (
        <>
          <div className="carto-computed-editor">
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <JsltEditor
                value={value.formule}
                onChange={(formule) => {
                  onChange?.({ ...value, formule })
                  test.reset()
                }}
                onRun={run}
                readOnly={locked}
                ariaLabel={t('cartoKeyRuleFormula')}
                catalogUrl={KEY_RULE_CATALOG}
              />
            </Suspense>
          </div>
          <span className="pg-help">{t('cartoKeyRuleFormulaHelp')}</span>
          {problems.map((p) => (
            <span key={`${p.code}:${p.detail}`} className="text-danger small" role="alert">
              {t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })}
            </span>
          ))}
          <div className="row carto-key-rule-test">
            <select
              className="select"
              aria-label={t('cartoKeyRuleTestObject')}
              value={picked}
              onChange={(e) => {
                setPicked(e.target.value)
                test.reset()
              }}
            >
              <option value="">{t('cartoKeyRuleTestEmpty')}</option>
              {mine.map((o) => (
                <option key={o.ref} value={o.key}>
                  {o.name ? `${o.key} — ${o.name}` : o.key}
                </option>
              ))}
            </select>
            <button type="button" className="btn btn-sm" disabled={!value.formule.trim() || test.isPending} onClick={run}>
              {t('cartoKeyRuleTest')}
            </button>
          </div>
          {test.data ? <KeyRuleResult preview={test.data} /> : null}
          <ErrorList messages={test.error ? errorMessages(t, test.error) : []} />
        </>
      ) : null}
    </section>
  )
}

function KeyRuleResult({ preview }: { preview: CartoKeyPreview }) {
  const { t } = useTranslation()
  if (preview.error) {
    return (
      <div className="stack" role="status">
        <span className="text-danger">
          {t(`cartoProblem_${preview.error.code}`, { detail: preview.error.detail, defaultValue: preview.error.message })}
        </span>
        {preview.error.code === 'key_rule_type_trigram_missing' ? <span className="muted small">{t('cartoKeyRuleTrigramHint')}</span> : null}
      </div>
    )
  }
  return (
    <div className="stack" role="status">
      <span>
        {t('cartoKeyRuleResult')} <code>{preview.key}</code>
      </span>
      {preview.key_valid ? null : <span className="text-danger small">{t('cartoKeyRuleKeyInvalid')}</span>}
      <span className="muted small">{t('cartoKeyRuleTestNumber', { number: preview.preview_number })}</span>
    </div>
  )
}
