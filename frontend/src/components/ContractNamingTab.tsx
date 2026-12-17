import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContractNaming, ContractNamingSection, NamingPreset, NamingPresetInput } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import { LabelSlugFields, useLabelSlug } from './LabelSlugFields'

// Onglet « Nommage des contrats » de la fenêtre d'une source (ticket 02db8d37). Gael,
// 17/12/2026 : « un paramétrage permettant de calculer automatiquement un nom de contrat » ;
// « tu vas le mettre dans un onglet spécifique nommage des contrats ». Le calcul est fait
// par le serveur (le même que pour l'exposition) : l'écran ne fait que montrer l'aperçu.
//
// Préréglages (ticket 369cfbd2) : Gael, « tu vas ajouter la possibilité de pouvoir créer un
// pré-reglage ». La source RÉFÉRENCE le préréglage (décision de Gael) : le modifier change le
// nommage de toutes les sources qui l'utilisent, d'où l'annonce du nombre de sources avant
// d'écrire ; « Détacher » recopie ses valeurs en règle propre.
//
// Gabarit de clé (ticket 9b83d39f) : facultatif, mêmes variables et mêmes mots à retirer que
// le gabarit du nom ; vide, la clé reste tirée du nom (Gael, 17/12/2026 : « ok fait le »).

/** Attente après la dernière frappe avant de recalculer l'aperçu. */
const PREVIEW_DELAY = 300
/** Préfixe des choix « préréglage » de la liste (les deux autres choix sont des mots). */
const PRESET_CHOICE = 'preset:'

export type NamingMode = 'none' | 'own' | 'preset'

/** Ce que la fenêtre garde du nommage pendant la saisie. */
export interface NamingDraft {
  mode: NamingMode
  template: string
  /** Mots à retirer, tels que tapés (séparés par des virgules). */
  words: string
  /** Gabarit de la clé ; vide : la clé est tirée du nom. */
  keyTemplate: string
  /** Slug du préréglage choisi (mode `preset`). */
  preset: string
}

function wordsOf(text: string): string[] {
  return text
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean)
}

export function namingDraftOf(section: ContractNamingSection | null | undefined): NamingDraft {
  const empty = { template: '', words: '', keyTemplate: '' }
  if (section && 'preset' in section) return { mode: 'preset', ...empty, preset: section.preset }
  if (!section) return { mode: 'none', ...empty, preset: '' }
  return { mode: 'own', ...fieldsOf(section), preset: '' }
}

interface RuleText {
  template: string
  words: string
  keyTemplate: string
}

/** Les champs saisis d'une règle (règle propre ou préréglage). */
function fieldsOf(rule: ContractNaming): RuleText {
  return {
    template: rule.template ?? '',
    words: (rule.remove_words ?? []).join(', '),
    keyTemplate: rule.key_template ?? '',
  }
}

/** La règle à envoyer : le gabarit de clé n'y est que rempli, comme dans le manifeste. */
function ruleOf({ template, words, keyTemplate }: RuleText): ContractNaming {
  const list = wordsOf(words)
  const key = keyTemplate.trim()
  return {
    template: template.trim(),
    ...(list.length > 0 ? { remove_words: list } : {}),
    ...(key ? { key_template: key } : {}),
  }
}

/** Vrai dès qu'un des trois champs est rempli : des mots seuls (ou un gabarit de clé seul)
 *  font une règle, appliquée à la proposition actuelle (ticket d24ccd99). Même lecture que
 *  `rule_from_mapping` côté serveur. */
function hasRule(rule: ContractNaming): boolean {
  return Boolean(rule.template || rule.remove_words?.length || rule.key_template)
}

function presetInput(label: string, fields: RuleText): NamingPresetInput {
  const { template = '', remove_words = [], key_template } = ruleOf(fields)
  return { label: label.trim(), template, remove_words, ...(key_template ? { key_template } : {}) }
}

/** La section à enregistrer : la référence du préréglage, la règle propre, ou un gabarit
 *  vide qui retire la règle (critère du ticket 02db8d37). */
export function namingOf(draft: NamingDraft): ContractNamingSection {
  if (draft.mode === 'preset') return { preset: draft.preset }
  if (draft.mode === 'none') return { template: '' }
  return ruleOf(draft)
}

/** La section telle que le manifeste la montrera ; null : la section est omise. */
export function namingInManifest(draft: NamingDraft): ContractNamingSection | null {
  const section = namingOf(draft)
  if ('preset' in section) return section
  if (!hasRule(section)) return null
  // Gabarit du nom vide : absent du manifeste, comme le serveur l'écrit.
  const { template, ...rest } = section
  return template ? section : rest
}

function useDebounced<T>(value: T, delay: number): T {
  const [current, setCurrent] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setCurrent(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return current
}

/** Gabarits et mots à retirer : saisis (règle propre, modification d'un préréglage) ou en
 *  lecture (préréglage choisi). */
function RuleFields({
  idPrefix,
  template,
  keyTemplate,
  words,
  onTemplate,
  onKeyTemplate,
  onWords,
}: {
  idPrefix: string
  template: string
  keyTemplate: string
  words: string
  onTemplate?: (value: string) => void
  onKeyTemplate?: (value: string) => void
  onWords?: (value: string) => void
}) {
  const { t } = useTranslation()
  const readOnly = onTemplate === undefined
  return (
    <>
      <div className="field">
        <label className="field-label" htmlFor={`${idPrefix}-template`}>
          {t('namingTemplate')}
        </label>
        <input
          id={`${idPrefix}-template`}
          className={readOnly ? 'input mono input-locked' : 'input mono'}
          value={template}
          readOnly={readOnly}
          placeholder={readOnly ? undefined : t('namingTemplatePlaceholder')}
          onChange={(e) => onTemplate?.(e.target.value)}
        />
        {readOnly ? null : <span className="field-hint">{t('namingTemplateHint')}</span>}
      </div>
      <div className="field">
        <label className="field-label" htmlFor={`${idPrefix}-key-template`}>
          {t('namingKeyTemplate')}
        </label>
        <input
          id={`${idPrefix}-key-template`}
          className={readOnly ? 'input mono input-locked' : 'input mono'}
          value={keyTemplate}
          readOnly={readOnly}
          placeholder={readOnly ? t('namingKeyTemplateFromName') : t('namingKeyTemplatePlaceholder')}
          onChange={(e) => onKeyTemplate?.(e.target.value)}
        />
        {readOnly ? null : <span className="field-hint">{t('namingKeyTemplateHint')}</span>}
      </div>
      <div className="field">
        <label className="field-label" htmlFor={`${idPrefix}-words`}>
          {t('namingWords')}
        </label>
        <input
          id={`${idPrefix}-words`}
          className={readOnly ? 'input input-locked' : 'input'}
          value={words}
          readOnly={readOnly}
          placeholder={readOnly ? undefined : t('namingWordsPlaceholder')}
          onChange={(e) => onWords?.(e.target.value)}
        />
        {readOnly ? null : <span className="field-hint">{t('namingWordsHint')}</span>}
      </div>
    </>
  )
}

type Panel = null | 'create' | 'edit' | 'delete'

export function ContractNamingTab({
  spaceId,
  branchId,
  slug,
  label,
  draft,
  onChange,
  previewSlot = null,
}: {
  spaceId: string
  branchId: string
  /** Où poser l'aperçu : la fenêtre de la source le met sous ses deux colonnes, sur toute
   *  sa largeur (Gael, 17/12/2026 : les lignes doivent aller jusqu'au bout à droite) ;
   *  absent, l'aperçu reste à la suite des réglages. */
  previewSlot?: HTMLElement | null
  /** Le slug de la source ; vide pendant une déclaration pas encore nommée. */
  slug: string
  /** Le libellé en cours de saisie, pour `{source}`. */
  label: string
  draft: NamingDraft
  onChange: (draft: NamingDraft) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const presetsKey = ['naming-presets', spaceId, branchId]
  const presetsQuery = useQuery({
    queryKey: presetsKey,
    queryFn: () => api.listNamingPresets(spaceId, branchId),
  })
  const presets = presetsQuery.data?.presets ?? []
  const current: NamingPreset | undefined =
    draft.mode === 'preset' ? presets.find((p) => p.slug === draft.preset) : undefined
  // Fichier supprimé à la main : la référence reste, signalée (ticket 369cfbd2).
  const missing = draft.mode === 'preset' && presetsQuery.isSuccess && current === undefined

  const [panel, setPanel] = useState<Panel>(null)
  const [edited, setEdited] = useState({ label: '', template: '', words: '', keyTemplate: '' })
  const created = useLabelSlug()

  // Pendant la modification d'un préréglage, l'aperçu montre les valeurs en cours de saisie :
  // la personne voit ce que deviendront les noms avant d'écrire pour toutes les sources.
  const asked = useDebounced(
    JSON.stringify({
      label,
      contract_naming: panel === 'edit' ? ruleOf(edited) : namingOf(draft),
    }),
    PREVIEW_DELAY,
  )
  const preview = useQuery({
    queryKey: ['contract-naming-preview', spaceId, branchId, slug, asked],
    queryFn: () => api.previewContractNaming(spaceId, branchId, slug, JSON.parse(asked)),
    enabled: slug !== '',
    retry: false,
    // Garde l'aperçu précédent pendant le calcul du suivant : la liste ne clignote pas.
    placeholderData: (previous) => previous,
  })
  const rows = preview.data?.contracts ?? []
  const duplicates = preview.data?.duplicates ?? 0

  const refreshPresets = () => queryClient.invalidateQueries({ queryKey: presetsKey })
  const createPreset = useMutation({
    mutationFn: () =>
      api.saveNamingPreset(spaceId, branchId, created.finalSlug, presetInput(created.label, draft), true),
    onSuccess: async (saved) => {
      await refreshPresets()
      // Critère du ticket : la source passe au préréglage qu'elle vient de créer.
      onChange({ ...draft, mode: 'preset', preset: saved.slug })
      created.reset()
      setPanel(null)
    },
  })
  const savePreset = useMutation({
    mutationFn: () =>
      api.saveNamingPreset(spaceId, branchId, draft.preset, presetInput(edited.label, edited), false),
    onSuccess: async () => {
      await refreshPresets()
      setPanel(null)
    },
  })
  const deletePreset = useMutation({
    mutationFn: () => api.deleteNamingPreset(spaceId, branchId, draft.preset),
    onSuccess: async () => {
      await refreshPresets()
      onChange({ ...draft, mode: 'none' })
      setPanel(null)
    },
  })

  const open = (next: Panel) => {
    createPreset.reset()
    savePreset.reset()
    deletePreset.reset()
    setPanel(next)
  }

  const choice = draft.mode === 'preset' ? `${PRESET_CHOICE}${draft.preset}` : draft.mode
  const choose = (value: string) => {
    open(null)
    if (value.startsWith(PRESET_CHOICE)) onChange({ ...draft, mode: 'preset', preset: value.slice(PRESET_CHOICE.length) })
    else onChange({ ...draft, mode: value as NamingMode })
  }

  const usedBy = current?.used_by ?? []
  const mutationError = createPreset.error ?? savePreset.error ?? deletePreset.error

  const previewField = (
      <div className="field">
        <span className="field-label">{t('namingPreview')}</span>
        {preview.isError ? <ErrorList messages={errorMessages(t, preview.error)} /> : null}
        {slug === '' ? (
          <span className="muted">{t('namingPreviewNoSlug')}</span>
        ) : preview.isPending ? (
          <span className="muted">{t('namingPreviewLoading')}</span>
        ) : rows.length === 0 && !preview.isError ? (
          <span className="muted">{t('namingPreviewEmpty')}</span>
        ) : rows.length > 0 ? (
          <>
            {duplicates > 0 ? (
              <div className="info-note" role="status">
                {t('namingDuplicates', { count: duplicates })}
              </div>
            ) : null}
            <div style={{ maxHeight: 320, overflow: 'auto' }}>
              <table className="table" aria-label={t('namingPreview')}>
                <thead>
                  <tr>
                    <th>{t('namingColFile')}</th>
                    <th>{t('namingColName')}</th>
                    <th>{t('namingColKey')}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.path}>
                      <td className="mono small" style={{ overflowWrap: 'anywhere' }}>
                        {r.exposure_path}
                      </td>
                      <td>
                        {r.name}
                        {r.by_rule ? null : (
                          <span className="badge badge-muted" title={t('namingFallbackHint')}>
                            {t('namingFallback')}
                          </span>
                        )}
                      </td>
                      <td className="mono small">
                        {r.key}
                        {r.duplicate ? <span className="badge badge-warn">{t('namingDuplicate')}</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : null}
      </div>
  )

  return (
    <div className="stack">
      {/* Ticket 1ffc4aab : les noms des contrats sont du travail humain, une règle changée ne
          les réécrit pas ; seule l'exposition suivante (proposition et reconnaissance) suit. */}
      <p className="muted small">{t('namingNoRename')}</p>
      <div className="field">
        <label className="field-label" htmlFor="n-mode">
          {t('namingMode')}
        </label>
        <select id="n-mode" className="input" value={choice} onChange={(e) => choose(e.target.value)}>
          <option value="none">{t('namingModeNone')}</option>
          <option value="own">{t('namingModeOwn')}</option>
          {presets.map((p) => (
            <option key={p.slug} value={`${PRESET_CHOICE}${p.slug}`}>
              {t('namingModePreset', { label: p.label })}
            </option>
          ))}
          {missing ? (
            <option value={choice}>{t('namingModePresetMissing', { slug: draft.preset })}</option>
          ) : null}
        </select>
        {draft.mode === 'none' ? <span className="field-hint">{t('namingModeNoneHint')}</span> : null}
      </div>

      {mutationError ? <ErrorList messages={errorMessages(t, mutationError)} /> : null}

      {draft.mode === 'own' ? (
        <>
          <RuleFields
            idPrefix="n"
            template={draft.template}
            keyTemplate={draft.keyTemplate}
            words={draft.words}
            onTemplate={(template) => onChange({ ...draft, template })}
            onKeyTemplate={(keyTemplate) => onChange({ ...draft, keyTemplate })}
            onWords={(words) => onChange({ ...draft, words })}
          />
          {panel === 'create' ? (
            <div className="card stack">
              <span className="field-hint">{t('namingPresetCreateHint')}</span>
              <div className="form-grid">
                <LabelSlugFields
                  idPrefix="np"
                  state={created}
                  labelText={t('namingPresetLabel')}
                  slugText={t('namingPresetSlug')}
                />
              </div>
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn btn-primary"
                  busy={createPreset.isPending}
                  busyText={t('namingPresetSaving')}
                  disabled={!created.label.trim() || !created.finalSlug}
                  onClick={() => createPreset.mutate()}
                >
                  {t('namingPresetCreate')}
                </BusyButton>
                <button type="button" className="btn" onClick={() => open(null)}>
                  {t('cancel')}
                </button>
              </div>
            </div>
          ) : (
            <div className="row">
              <button type="button" className="btn" disabled={!hasRule(ruleOf(draft))} onClick={() => open('create')}>
                {t('namingSaveAsPreset')}
              </button>
            </div>
          )}
        </>
      ) : null}

      {missing ? (
        <div className="info-note" role="alert">
          {t('namingPresetMissing', { slug: draft.preset })}
        </div>
      ) : null}

      {current !== undefined ? (
        panel === 'edit' ? (
          <div className="card stack">
            <div className="info-note" role="status">
              {usedBy.length > 0
                ? t('namingPresetEditWarning', { count: usedBy.length, sources: usedBy.join(', ') })
                : t('namingPresetEditUnused')}
            </div>
            <div className="field">
              <label className="field-label" htmlFor="ne-label">
                {t('namingPresetLabel')}
              </label>
              <input
                id="ne-label"
                className="input"
                value={edited.label}
                onChange={(e) => setEdited({ ...edited, label: e.target.value })}
              />
            </div>
            <RuleFields
              idPrefix="ne"
              template={edited.template}
              keyTemplate={edited.keyTemplate}
              words={edited.words}
              onTemplate={(template) => setEdited({ ...edited, template })}
              onKeyTemplate={(keyTemplate) => setEdited({ ...edited, keyTemplate })}
              onWords={(words) => setEdited({ ...edited, words })}
            />
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={savePreset.isPending}
                busyText={t('namingPresetSaving')}
                disabled={!hasRule(ruleOf(edited))}
                onClick={() => savePreset.mutate()}
              >
                {t('namingPresetSave')}
              </BusyButton>
              <button type="button" className="btn" onClick={() => open(null)}>
                {t('cancel')}
              </button>
            </div>
          </div>
        ) : (
          <>
            <RuleFields idPrefix="n" {...fieldsOf(current)} />
            <span className="field-hint">
              {usedBy.length > 0
                ? t('namingPresetUsedBy', { count: usedBy.length, sources: usedBy.join(', ') })
                : t('namingPresetUnused')}
            </span>
            {panel === 'delete' ? (
              <div className="card stack">
                <span>{t('namingPresetDeleteConfirm', { label: current.label })}</span>
                <div className="row">
                  <BusyButton
                    type="button"
                    className="btn btn-danger"
                    busy={deletePreset.isPending}
                    busyText={t('namingPresetDeleting')}
                    onClick={() => deletePreset.mutate()}
                  >
                    {t('namingPresetDelete')}
                  </BusyButton>
                  <button type="button" className="btn" onClick={() => open(null)}>
                    {t('cancel')}
                  </button>
                </div>
              </div>
            ) : (
              <div className="row">
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setEdited({ label: current.label, ...fieldsOf(current) })
                    open('edit')
                  }}
                >
                  {t('namingPresetEdit')}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() =>
                    onChange({ mode: 'own', ...fieldsOf(current), preset: '' })
                  }
                >
                  {t('namingPresetDetach')}
                </button>
                <button type="button" className="btn btn-danger" onClick={() => open('delete')}>
                  {t('namingPresetDelete')}
                </button>
              </div>
            )}
          </>
        )
      ) : null}

      {previewSlot ? createPortal(previewField, previewSlot) : previewField}
    </div>
  )
}
