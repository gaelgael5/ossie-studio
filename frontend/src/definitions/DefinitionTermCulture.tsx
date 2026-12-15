import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DefinitionDetail, DefinitionLanguage } from '../apiClient'
import { CultureSelect, cultureName } from './DefinitionCultures'

// Culture du terme et pluriels calculés (epic b4ec4298). Ticket 071aa423, Gael : « que le
// système détecte la langue et propose une coche […] que l'utilisateur pourra modifier en
// cas d'erreur ». Ticket 85b7abe2 (15/12/2026) : la langue devient la culture du terme,
// « par défaut celle de l'utilisateur » ; la langue détectée reste proposée pour une
// définition d'avant, et signalée quand elle contredit la culture choisie.
// Les pluriels et la détection viennent toujours du serveur — à la lecture avec la
// définition, pendant la saisie par `/apercu` : aucune règle n'est recopiée ici (interdit
// par le ticket 071aa423, les deux repérages divergeraient).

// Les langues que le serveur sait détecter : pour une autre, il ne peut rien contredire.
const DETECTED: readonly string[] = ['fr', 'en']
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

/** Dans la fiche en lecture : la culture du terme (et si Ossie l'a proposée) puis les pluriels. */
export function DefinitionTermCultureReading({ detail }: { detail: DefinitionDetail }) {
  const { t, i18n } = useTranslation()
  return (
    <>
      <dt>{t('definitionTermCulture')}</dt>
      <dd>
        {cultureName(detail.culture, i18n.language)} <span className="pill carto-key">{detail.culture}</span>
        {detail.culture_chosen ? null : <span className="muted"> ({t('definitionTermCultureSuggested')})</span>}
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
  /** La culture des synonymes qui ne sont pas dans celle du terme. */
  synonymCultures: Record<string, string>
  /** Vide : rien de choisi (définition d'avant), la langue détectée s'applique et rien ne s'écrit. */
  culture: string
  onCulture: (culture: string) => void
  /** Vrai : la définition enregistrée n'a pas de culture choisie ; « proposée par Ossie » reste offerte. */
  suggestible: boolean
  pluralsEnabled: boolean
  onPluralsEnabled: (enabled: boolean) => void
  /** La langue détectée à la dernière lecture, en attendant l'aperçu. */
  detected: DefinitionLanguage
}

/** En édition : le choix de la culture du terme, la case « pas de pluriel » et l'aperçu des pluriels. */
export function DefinitionTermCultureEditor(props: EditorProps) {
  const { t, i18n } = useTranslation()
  const { spaceId, branchId, definitionKey, culture, pluralsEnabled } = props
  const term = useSettled(props.term.trim())
  const synonyms = useSettled(props.synonyms.join('\n'))
  const synonymCultures = useSettled(JSON.stringify(props.synonymCultures))
  const preview = useQuery({
    queryKey: ['definitionPlurals', spaceId, branchId, definitionKey, term, synonyms, synonymCultures, culture, pluralsEnabled],
    queryFn: () =>
      api.previewDefinitionPlurals(spaceId, branchId, {
        key: definitionKey,
        term,
        synonyms: synonyms ? synonyms.split('\n') : [],
        culture: culture || null,
        synonym_cultures: JSON.parse(synonymCultures) as Record<string, string>,
        plurals_enabled: pluralsEnabled,
      }),
    enabled: Boolean(term),
    placeholderData: (previous) => previous,
  })
  const detected = preview.data?.culture_detected ?? props.detected
  const detectedName = cultureName(detected, i18n.language)
  // La culture choisie contredit la langue détectée (sur une langue que le serveur détecte).
  const language = culture.split('-')[0].toLowerCase()
  const contradicted = Boolean(term) && DETECTED.includes(language) && language !== detected
  return (
    <div className="field">
      <label className="field-label" htmlFor="definition-culture">
        {t('definitionTermCulture')}
      </label>
      <CultureSelect
        id="definition-culture"
        value={culture}
        onChange={props.onCulture}
        empty={props.suggestible || !culture ? `${detectedName} — ${t('definitionTermCultureSuggested')}` : undefined}
      />
      {contradicted ? (
        <span className="field-hint row small">
          {t('definitionTermCultureDetected', { name: detectedName })}
          <button type="button" className="btn btn-sm" onClick={() => props.onCulture(detected)}>
            {t('definitionTermCultureUseDetected', { name: detectedName })}
          </button>
        </span>
      ) : null}
      <span className="field-hint">{t('definitionTermCultureHint')}</span>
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
