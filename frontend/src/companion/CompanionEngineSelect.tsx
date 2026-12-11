import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CompanionEngineChoiceInput, CompanionEngineOption } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { useCompanion } from './CompanionProvider'

// Sélecteur du moteur, dans le volet (ticket 9ab86ed6) : Copilot, ou une connexion puis un
// modèle. Créé par ce ticket ; le ticket 6f84fe9f (modèles de Copilot) l'étendra au lieu
// d'en créer un second. Règles reprises de 6f84fe9f : changer vide la conversation après
// confirmation quand elle n'est pas vide ; annuler ne change rien ; rechoisir le choix en
// cours n'efface rien ; désactivé pendant un tour. Les options viennent du serveur, qui
// revérifie tout choix : l'écran ne propose que ce qu'il accepterait.

function optionKey(o: { companion_id: string; connection_id?: string | null }): string {
  return `${o.companion_id}:${o.connection_id ?? ''}`
}

function sameChoice(
  a: CompanionEngineChoiceInput,
  b: { companion_id: string; connection_id: string | null; model: string } | null,
): boolean {
  return (
    b !== null &&
    a.companion_id === b.companion_id &&
    (a.connection_id ?? null) === b.connection_id &&
    (a.model ?? '') === b.model
  )
}

export function CompanionEngineSelect() {
  const { t } = useTranslation()
  const companion = useCompanion()
  // Connexion prise dans la première liste, en attente de son modèle : rien n'est
  // enregistré (ni effacé) tant que le modèle n'est pas choisi.
  const [draft, setDraft] = useState<string | null>(null)
  const [pending, setPending] = useState<CompanionEngineChoiceInput | null>(null)
  const [error, setError] = useState<unknown>(null)
  const engine = companion?.engine
  const options = engine?.options ?? []
  // Copilot seul (ou rien) : pas de sélecteur, le volet reste celui d'avant. Un seul choix
  // possible (ticket ecde63ad, décision 5) : il est imposé, affiché sans sélecteur
  // (`CompanionEngineRuleNotes`).
  if (!companion || !options.some((o) => o.connection_id) || engine?.imposed) return null
  const current = engine?.valid ? (engine.choice ?? null) : null
  const selectedKey = draft ?? (current ? optionKey(current) : '')
  const selected = options.find((o) => optionKey(o) === selectedKey)
  const busy = companion.sending || companion.choosing

  const save = async (input: CompanionEngineChoiceInput) => {
    setError(null)
    try {
      await companion.chooseEngine(input)
      setDraft(null)
      setPending(null)
    } catch (e) {
      setError(e)
    }
  }
  const apply = (input: CompanionEngineChoiceInput) => {
    if (sameChoice(input, current)) {
      setDraft(null)
      return
    }
    // Conversation vide : rien à perdre, pas de confirmation (règle du ticket 6f84fe9f).
    // Choix d'avant devenu interdit (ticket ecde63ad) : rester n'est pas possible, donc rien
    // à confirmer — le volet dira ensuite pourquoi la conversation a été vidée.
    if ((companion.messages.length === 0 && companion.turns.length === 0) || engine?.stale) void save(input)
    else setPending(input)
  }
  const onEngine = (key: string) => {
    const option = options.find((o) => optionKey(o) === key)
    if (!option) return
    if (!option.connection_id) {
      setDraft(null)
      apply({ companion_id: option.companion_id })
      return
    }
    setDraft(current && optionKey(current) === key ? null : key)
  }
  const onModel = (model: string) => {
    if (!selected?.connection_id || !model) return
    apply({ companion_id: selected.companion_id, connection_id: selected.connection_id, model })
  }
  const engineId = 'companion-engine'
  return (
    <div className="companion-engine stack stack-tight">
      <div className="row">
        <label className="field-label" htmlFor={engineId}>
          {t('companionEngineLabel')}
        </label>
        <select
          id={engineId}
          className="select"
          value={selectedKey}
          disabled={busy || pending !== null}
          onChange={(e) => onEngine(e.target.value)}
        >
          {selectedKey === '' ? <option value="">{t('companionEngineChoose')}</option> : null}
          {options.map((o) => (
            <option key={optionKey(o)} value={optionKey(o)}>
              {o.personal_key ? t('companionPersonalKey', { label: o.label }) : o.label}
            </option>
          ))}
        </select>
        {selected?.connection_id ? (
          <ModelSelect
            option={selected}
            value={draft ? '' : (current?.model ?? '')}
            disabled={busy || pending !== null}
            onChange={onModel}
          />
        ) : null}
      </div>
      {engine?.stale ? (
        <p className="info-note small">{t('companionEngineStale')}</p>
      ) : engine?.choice && !engine.valid ? (
        <p className="info-note small">{t('companionEngineGone')}</p>
      ) : null}
      {pending ? (
        <div className="companion-confirm" role="alertdialog" aria-label={t('companionModelLabel')}>
          <p>{t('companionEngineChangeConfirmText')}</p>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={companion.choosing}
              busyText={t('companionEngineChangeBusy')}
              disabled={companion.sending}
              onClick={() => void save(pending)}
            >
              {t('companionEngineChangeConfirm')}
            </BusyButton>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setPending(null)
                setDraft(null)
                setError(null)
              }}
            >
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : null}
      <ErrorList messages={error ? errorMessages(t, error) : []} />
    </div>
  )
}

function ModelSelect({
  option,
  value,
  disabled,
  onChange,
}: {
  option: CompanionEngineOption
  value: string
  disabled: boolean
  onChange: (model: string) => void
}) {
  const { t } = useTranslation()
  const connectionId = option.connection_id ?? ''
  // Sans liste autorisée (« tous ») : les modèles que la connexion annonce, lus par le
  // serveur avec la clé retenue pour la personne (la clé ne vient jamais à l'écran).
  const announced = useQuery({
    queryKey: ['companion-connection-models', connectionId],
    queryFn: () => api.getCompanionConnectionModels(connectionId),
    enabled: option.models == null,
  })
  const models =
    option.models != null
      ? option.models.map((id) => ({ id, display_name: '' }))
      : (announced.data?.models ?? [])
  const selectId = 'companion-model'
  return (
    <>
      <label className="field-label" htmlFor={selectId}>
        {t('companionModelLabel')}
      </label>
      <select
        id={selectId}
        className="select"
        value={value}
        disabled={disabled || announced.isLoading}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">{announced.isLoading ? t('companionModelsLoading') : t('companionModelChoose')}</option>
        {/* Un modèle choisi qui n'est plus annoncé reste affiché : le serveur dira s'il sert encore. */}
        {value && !models.some((m) => m.id === value) ? <option value={value}>{value}</option> : null}
        {models.map((m) => (
          <option key={m.id} value={m.id}>
            {m.display_name || m.id}
          </option>
        ))}
      </select>
      <ErrorList messages={announced.error ? errorMessages(t, announced.error) : []} />
    </>
  )
}
