import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CompanionEngineChoice } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { COMPANION_PERSONALIZATION_PATH } from './personalization/paths'
import { useCompanion } from './CompanionProvider'

// Ce que les règles de choix de l'administrateur changent dans le volet (ticket ecde63ad).
// L'écran ne décide rien : le serveur dit l'effet de la règle (choix imposé, choix devenu
// interdit, clé à saisir, aucun moteur permis) et refuse lui-même tout choix interdit.

/** Sous le sélecteur : le choix imposé, l'explication d'une conversation vidée, et les
 * connexions où la personne pourrait mettre sa clé. */
export function CompanionEngineRuleNotes() {
  const { t } = useTranslation()
  const companion = useCompanion()
  const engine = companion?.engine
  if (!companion || !engine) return null
  const imposed = engine.imposed
  const notice = companion.engineNotice
  const needed = engine.personal_needed ?? []
  return (
    <>
      {imposed ? (
        <p className="info-note small companion-engine-imposed">
          {imposed.model
            ? t('companionEngineImposed', { label: imposed.label, model: imposed.model })
            : t('companionEngineImposedCopilot', { label: imposed.label })}
        </p>
      ) : null}
      {companion.imposeError ? (
        <div className="stack stack-tight">
          <ErrorList messages={errorMessages(t, companion.imposeError)} />
          <button type="button" className="btn btn-sm" disabled={companion.choosing} onClick={companion.retryImpose}>
            {t('companionEngineImposeRetry')}
          </button>
        </div>
      ) : null}
      {notice ? (
        <div className="info-note small row" role="status">
          <span>{t(notice === 'switched' ? 'companionEngineSwitched' : 'companionEngineCleared')}</span>
          <button
            type="button"
            className="btn btn-sm"
            aria-label={t('companionEngineNoticeDismiss')}
            title={t('companionEngineNoticeDismiss')}
            onClick={companion.dismissEngineNotice}
          >
            ×
          </button>
        </div>
      ) : null}
      {/* Rien d'utilisable : c'est le corps du volet qui invite (`CompanionRuleBlocked`). */}
      {needed.length > 0 && engine.options.length > 0 ? <PersonalKeyInvite engine={engine} /> : null}
    </>
  )
}

/** Le volet ne peut rien proposer à cause de la règle : aucun moteur permis, ou seulement
 * des connexions où la personne n'a pas encore mis sa clé. Null : rien à en dire. */
export function ruleBlocked(engine: CompanionEngineChoice | null | undefined): 'none' | 'key' | null {
  if (!engine) return null
  if (engine.none_permitted) return 'none'
  if ((engine.personal_needed ?? []).length > 0 && engine.options.length === 0) return 'key'
  return null
}

/** Le corps du volet quand la règle ne laisse rien à utiliser : un message, pas une erreur
 * technique (critère du ticket), et l'invitation à saisir sa clé quand elle suffirait. */
export function CompanionRuleBlocked({ kind }: { kind: 'none' | 'key' }) {
  const { t } = useTranslation()
  const engine = useCompanion()?.engine
  if (kind === 'none' || !engine) return <p className="companion-empty muted">{t('companionNonePermitted')}</p>
  return (
    <div className="companion-empty">
      <PersonalKeyInvite engine={engine} />
    </div>
  )
}

function PersonalKeyInvite({ engine }: { engine: CompanionEngineChoice }) {
  const { t } = useTranslation()
  const labels = (engine.personal_needed ?? []).map((c) => c.label).join(', ')
  return (
    <div className="info-note small stack stack-tight">
      <span>{t('companionPersonalKeyNeeded', { labels })}</span>
      <Link to={COMPANION_PERSONALIZATION_PATH} className="btn btn-sm">
        {t('companionEnterKey')}
      </Link>
    </div>
  )
}
