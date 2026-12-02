import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { type WriteRequest, useCompanion } from './CompanionProvider'

// Demande de confirmation d'une écriture du compagnon (ticket 33ce53bb ; Gael : « pour
// les écritures on peut [confirmer] »). Quelle primitive, sur quel objet (ses
// arguments), et si elle est destructrice. L'appel ne part qu'après « Accepter » ;
// « Refuser » rend un refus au compagnon. Ce qui est écrit va dans le brouillon de la
// personne, jamais publié.

/** Un argument lisible en une ligne : texte tel quel, le reste en JSON, tronqué. */
function display(value: unknown): string {
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > 160 ? `${text.slice(0, 160)}…` : text
}

export function WriteConfirmation({ request }: { request: WriteRequest }) {
  const { t } = useTranslation()
  const companion = useCompanion()
  const [answered, setAnswered] = useState<boolean | null>(null)
  const decide = useMutation({
    mutationFn: (accepted: boolean) => companion!.decide(request.id, accepted),
    onSuccess: (_void, accepted) => setAnswered(accepted),
  })
  const state = request.accepted ?? answered
  const entries = Object.entries(request.arguments)
  return (
    <div
      className={`companion-confirm-card${request.destructive ? ' companion-confirm-destructive' : ''}`}
      role="group"
      aria-label={t('companionConfirmTitle')}
    >
      <p className="companion-confirm-head">
        <strong>{t('companionConfirmTitle')}</strong>
        {request.destructive ? <span className="badge badge-warn">{t('companionConfirmDestructive')}</span> : null}
      </p>
      <p>
        {t(`mcpPrim.${request.tool}`, { defaultValue: request.tool })} <code>{request.tool}</code>
      </p>
      {entries.length > 0 ? (
        <dl className="companion-confirm-args">
          {entries.map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{display(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <p className="muted small">{t('companionConfirmDraft')}</p>
      <ErrorList messages={decide.error ? errorMessages(t, decide.error) : []} />
      {state === null || state === undefined ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={decide.isPending && decide.variables === true}
            busyText={t('companionConfirmBusy')}
            disabled={decide.isPending}
            onClick={() => decide.mutate(true)}
          >
            {t('companionConfirmAccept')}
          </BusyButton>
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={decide.isPending && decide.variables === false}
            busyText={t('companionConfirmBusy')}
            disabled={decide.isPending}
            onClick={() => decide.mutate(false)}
          >
            {t('companionConfirmRefuse')}
          </BusyButton>
        </div>
      ) : (
        <p className={`small ${state ? '' : 'muted'}`}>{state ? t('companionConfirmAccepted') : t('companionConfirmRefused')}</p>
      )}
    </div>
  )
}
