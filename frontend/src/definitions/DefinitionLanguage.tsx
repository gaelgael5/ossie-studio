import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DefinitionLanguage, DefinitionSummary } from '../apiClient'

// Langue du terme et pluriels calculés (epic b4ec4298, ticket 071aa423). Gael : « que le
// système détecte la langue et propose une coche […] que l'utilisateur pourra modifier en
// cas d'erreur ». Les pluriels viennent toujours du serveur — à la lecture avec la
// définition, pendant la saisie par `/apercu` : aucune règle de pluriel ni de détection
// n'est recopiée ici (interdit par le ticket, les deux repérages divergeraient).

const LANGUAGES: DefinitionLanguage[] = ['fr', 'en']
const LANGUAGE_LABEL = { fr: 'definitionLanguageFr', en: 'definitionLanguageEn' } as const
// Le serveur n'est interrogé qu'une fois la frappe posée, pas à chaque lettre.
const PREVIEW_DELAY_MS = 250

/** Les pluriels en pastilles, « aucun », ou « coupés » quand la case est cochée. */
function PluralsValue({ plurals, enabled }: { plurals: string[]; enabled: boolean }) {
  const { t } = useTranslation()
  if (!enabled) return <span className="muted">{t('definitionPluralsDisabled')}</span>
  if (plurals.length === 0) return <span className="muted">{t('definitionPluralsNone')}</span>
  return (
    <span className="pg-chips">
      {plurals.map((p) => (
        <span key={p} className="pg-tag">
          {p}
        </span>
      ))}
    </span>
  )
}

/** Dans la fiche en lecture : la langue (et si Ossie l'a proposée) puis les pluriels. */
export function DefinitionLanguageReading({ detail }: { detail: DefinitionSummary }) {
  const { t } = useTranslation()
  return (
    <>
      <dt>{t('definitionLanguage')}</dt>
      <dd>
        {t(LANGUAGE_LABEL[detail.language])}
        {detail.language_chosen ? null : <span className="muted"> ({t('definitionLanguageSuggested')})</span>}
      </dd>
      <dt>{t('definitionPlurals')}</dt>
      <dd>
        <PluralsValue plurals={detail.plurals} enabled={detail.plurals_enabled} />
      </dd>
    </>
  )
}

function useSettled<T>(value: T): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), PREVIEW_DELAY_MS)
    return () => clearTimeout(timer)
  }, [value])
  return settled
}

interface EditorProps {
  spaceId: string
  branchId: string
  /** Vide pour une nouvelle définition. */
  definitionKey: string
  term: string
  synonyms: string[]
  /** null : rien de choisi, la langue détectée s'applique et rien ne s'écrit. */
  language: DefinitionLanguage | null
  onLanguage: (language: DefinitionLanguage) => void
  pluralsEnabled: boolean
  onPluralsEnabled: (enabled: boolean) => void
  /** La langue détectée à la dernière lecture, en attendant l'aperçu. */
  detected: DefinitionLanguage
}

/** En édition : la coche de langue, la case « pas de pluriel » et l'aperçu des pluriels. */
export function DefinitionLanguageEditor(props: EditorProps) {
  const { t } = useTranslation()
  const { spaceId, branchId, definitionKey, language, pluralsEnabled } = props
  const term = useSettled(props.term.trim())
  const synonyms = useSettled(props.synonyms.join('\n'))
  const preview = useQuery({
    queryKey: ['definitionPlurals', spaceId, branchId, definitionKey, term, synonyms, language, pluralsEnabled],
    queryFn: () =>
      api.previewDefinitionPlurals(spaceId, branchId, {
        key: definitionKey,
        term,
        synonyms: synonyms ? synonyms.split('\n') : [],
        language,
        plurals_enabled: pluralsEnabled,
      }),
    enabled: Boolean(term),
    placeholderData: (previous) => previous,
  })
  const detected = preview.data?.language_detected ?? props.detected
  const shown = language ?? detected
  return (
    <div className="field">
      <span className="field-label" id="definition-language">
        {t('definitionLanguage')}
      </span>
      <div className="row" role="radiogroup" aria-labelledby="definition-language">
        {LANGUAGES.map((value) => (
          <label key={value} className="row small">
            <input type="radio" checked={shown === value} onChange={() => props.onLanguage(value)} />
            {t(LANGUAGE_LABEL[value])}
            {language === null && value === detected ? <span className="muted">({t('definitionLanguageSuggested')})</span> : null}
          </label>
        ))}
      </div>
      <span className="field-hint">{t('definitionLanguageHint')}</span>
      <label className="row small">
        <input type="checkbox" checked={!pluralsEnabled} onChange={(e) => props.onPluralsEnabled(!e.target.checked)} />
        {t('definitionPluralsOff')}
      </label>
      <div className="row small" aria-label={t('definitionPlurals')}>
        <span className="muted">{t('definitionPlurals')}</span>
        <PluralsValue plurals={term ? (preview.data?.plurals ?? []) : []} enabled={pluralsEnabled} />
      </div>
      <span className="field-hint">{t('definitionPluralsHint')}</span>
    </div>
  )
}
