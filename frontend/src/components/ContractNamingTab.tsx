import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContractNaming } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from './ErrorList'

// Onglet « Nommage des contrats » de la fenêtre d'une source (ticket 02db8d37). Gael,
// 17/12/2026 : « un paramétrage permettant de calculer automatiquement un nom de contrat » ;
// « tu vas le mettre dans un onglet spécifique nommage des contrats ». Le calcul est fait
// par le serveur (le même que pour l'exposition) : l'écran ne fait que montrer l'aperçu.

/** Attente après la dernière frappe avant de recalculer l'aperçu. */
const PREVIEW_DELAY = 300

/** Ce que la fenêtre garde de la règle pendant la saisie. */
export interface NamingDraft {
  template: string
  /** Mots à retirer, tels que tapés (séparés par des virgules). */
  words: string
}

export function namingDraftOf(rule: ContractNaming | null | undefined): NamingDraft {
  return { template: rule?.template ?? '', words: (rule?.remove_words ?? []).join(', ') }
}

/** La règle à enregistrer ; gabarit vide : pas de règle (critère du ticket). */
export function namingOf(draft: NamingDraft): ContractNaming {
  const words = draft.words
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean)
  return { template: draft.template.trim(), ...(words.length > 0 ? { remove_words: words } : {}) }
}

function useDebounced<T>(value: T, delay: number): T {
  const [current, setCurrent] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setCurrent(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return current
}

export function ContractNamingTab({
  spaceId,
  branchId,
  slug,
  label,
  draft,
  onChange,
}: {
  spaceId: string
  branchId: string
  /** Le slug de la source ; vide pendant une déclaration pas encore nommée. */
  slug: string
  /** Le libellé en cours de saisie, pour `{source}`. */
  label: string
  draft: NamingDraft
  onChange: (draft: NamingDraft) => void
}) {
  const { t } = useTranslation()
  const asked = useDebounced(JSON.stringify({ label, contract_naming: namingOf(draft) }), PREVIEW_DELAY)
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

  return (
    <div className="stack">
      {/* Ticket 1ffc4aab : les noms des contrats sont du travail humain, une règle changée ne
          les réécrit pas ; seule l'exposition suivante (proposition et reconnaissance) suit. */}
      <p className="muted small">{t('namingNoRename')}</p>
      <div className="field">
        <label className="field-label" htmlFor="n-template">
          {t('namingTemplate')}
        </label>
        <input
          id="n-template"
          className="input mono"
          value={draft.template}
          placeholder={t('namingTemplatePlaceholder')}
          onChange={(e) => onChange({ ...draft, template: e.target.value })}
        />
        <span className="field-hint">{t('namingTemplateHint')}</span>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="n-words">
          {t('namingWords')}
        </label>
        <input
          id="n-words"
          className="input"
          value={draft.words}
          placeholder={t('namingWordsPlaceholder')}
          onChange={(e) => onChange({ ...draft, words: e.target.value })}
        />
        <span className="field-hint">{t('namingWordsHint')}</span>
      </div>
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
    </div>
  )
}
