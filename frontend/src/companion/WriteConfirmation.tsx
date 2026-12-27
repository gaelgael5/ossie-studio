import { useState } from 'react'
import { type QueryClient, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { ContratDetail } from '../apiClient'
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

/** L'écriture remplace-t-elle la description déjà renseignée d'un contrat (ticket
 *  17e78b64 : « la confirmation signale le remplacement ») ? Lue dans les fiches de contrat
 *  déjà chargées par l'écran : le volet ne relit rien pour une carte de confirmation, et
 *  une fiche jamais ouverte n'a pas été vue par la personne. */
export function replacesContractDescription(request: WriteRequest, queryClient: QueryClient): boolean {
  const args = request.arguments
  if (request.server || request.tool !== 'patch_document' || args.document_type !== 'contrat') return false
  const operations = Array.isArray(args.operations) ? (args.operations as { path?: unknown }[]) : []
  if (!operations.some((op) => op?.path === '$.description')) return false
  const key = (args.identity as { key?: unknown } | undefined)?.key
  return queryClient
    .getQueriesData<ContratDetail>({ queryKey: ['contrat'] })
    .some(([, data]) => data?.key === key && Boolean(data?.description?.trim()))
}

export function WriteConfirmation({ request }: { request: WriteRequest }) {
  const { t } = useTranslation()
  const companion = useCompanion()
  const queryClient = useQueryClient()
  const [answered, setAnswered] = useState<boolean | null>(null)
  const decide = useMutation({
    mutationFn: (accepted: boolean) => companion!.decide(request.id, accepted),
    onSuccess: (_void, accepted) => setAnswered(accepted),
  })
  const state = request.accepted ?? answered
  const entries = Object.entries(request.arguments)
  // Un outil d'un MCP supplémentaire (ticket e1c4c9ae) : l'appel part chez un tiers, hors
  // du brouillon. La carte le dit, et nomme ce MCP par le libellé de son catalogue.
  const title = t(request.server ? 'companionConfirmExternalTitle' : 'companionConfirmTitle')
  return (
    <div
      className={`companion-confirm-card${request.destructive ? ' companion-confirm-destructive' : ''}`}
      role="group"
      aria-label={title}
    >
      <p className="companion-confirm-head">
        <strong>{title}</strong>
        {request.destructive ? <span className="badge badge-warn">{t('companionConfirmDestructive')}</span> : null}
        {request.otherSpace ? <span className="badge badge-warn">{t('companionConfirmOtherSpace')}</span> : null}
      </p>
      {/* Écrire dans un autre espace est permis si la personne le demande (ticket b8198b6f,
          décision 4 de Gael) : la carte le dit avant tout le reste, et nomme cet espace. */}
      {request.otherSpace ? (
        <p className="warn-note small">{t('companionConfirmOtherSpaceText', { ...request.otherSpace })}</p>
      ) : null}
      <p>
        {request.server
          ? t('companionConfirmExternal', { server: request.server })
          : t(`mcpPrim.${request.tool}`, { defaultValue: request.tool })}{' '}
        <code>{request.tool}</code>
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
      {replacesContractDescription(request, queryClient) ? (
        <p className="small">
          <span className="badge badge-warn">{t('companionConfirmReplacesDescription')}</span>
        </p>
      ) : null}
      <p className="muted small">{t(request.server ? 'companionConfirmExternalNote' : 'companionConfirmDraft')}</p>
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
