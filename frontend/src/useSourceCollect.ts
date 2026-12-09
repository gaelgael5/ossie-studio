import { useEffect, useRef } from 'react'
import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from './apiClient'
import type { CollectJobStatus, CollectReport } from './apiClient'
import { errorMessages, translateError } from './errors'

const POLL_MS = 2000

/** Une collecte faite efface le badge « À mettre à jour » de la source (ticket ccb505f1) :
 * la liste des sources, son bloc « Surveillance » et l'indicateur de l'en-tête se relisent. */
function refreshWatchSignals(queryClient: QueryClient) {
  for (const key of ['sources', 'branchWatch', 'outdatedWatches']) {
    void queryClient.invalidateQueries({ queryKey: [key] })
  }
}

// Lectures de l'explorateur raw (RawExplorer, RawPreview, RawExclusive, RawChanges), tenues
// fraîches 30 s pour ne pas relire la copie de travail à chaque clic : une collecte réussie
// change précisément la couche raw, sans cela l'explorateur rouvert redisait « jamais
// collectée » ou montrait les anciens objets (ticket 817c3baa). Une collecte en échec
// n'a rien écrit : l'explorateur garde ses lectures.
const RAW_QUERY_KEYS = ['rawSources', 'rawTree', 'rawFolder', 'rawSearch', 'rawObject', 'rawCollectChanges', 'review']

function refreshRawLayer(queryClient: QueryClient) {
  for (const key of RAW_QUERY_KEYS) void queryClient.invalidateQueries({ queryKey: [key] })
}

/** Ce que vise une collecte, figé au clic. */
interface CollectTarget {
  spaceId: string
  branchId: string
  slug: string
  force: boolean
  /** Début de la tâche connue au clic (ticket 16619dd5) : un état qui le porte encore
   * est celui de la collecte précédente. */
  previousStartedAt: string | null
}

// Collecte d'une source, suivie côté serveur : elle survit à un rechargement de
// la page (l'état est redemandé à l'ouverture). Le rapport vient soit de la
// réponse directe (collecte courte), soit de l'état « done » de la tâche.
export function useSourceCollect(spaceId: string | null, branchId: string | null, slug: string) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const ready = !!spaceId && !!branchId && !!slug
  const statusKey = ['collect-status', spaceId, branchId, slug]

  // La cible voyage dans les variables (ticket 1efe3364) : TanStack remplace les options
  // d'une mutation en attente à chaque rendu, un `onSuccess` qui lirait la source du rendu
  // rangerait le compte rendu de `a` sous `b` quand la fiche change de source (ou d'espace)
  // avant la réponse. Les variables, elles, restent celles du clic.
  const start = useMutation({
    mutationFn: (target: CollectTarget) =>
      api.collectSource(target.spaceId, target.branchId, target.slug, target.force),
    onSuccess: (r, target) => {
      const key = ['collect-status', target.spaceId, target.branchId, target.slug]
      // Réponse directe (rapport) ou tâche en cours : l'état serveur fait foi.
      if (!('state' in r)) {
        queryClient.setQueryData<CollectJobStatus>(key, { state: 'done', report: r })
        refreshWatchSignals(queryClient)
        // Ici aussi, pas seulement au passage de « running » à « done » : la fiche a pu
        // changer de source avant la réponse, l'effet ci-dessous ne la verrait pas.
        refreshRawLayer(queryClient)
      } else queryClient.setQueryData<CollectJobStatus>(key, r)
    },
  })
  // L'état de la mutation (en cours, erreur) ne se montre que sur la source pour laquelle
  // elle est partie : la fiche ne se remonte pas d'une source à l'autre (ticket 1efe3364).
  const launched = start.variables
  const mine =
    launched !== undefined && launched.spaceId === spaceId && launched.branchId === branchId && launched.slug === slug
  const waiting = mine && start.isPending

  // Interrogé aussi pendant que le POST attend (jusqu'à 20 s côté serveur, ticket 16619dd5) :
  // l'avancement de la nouvelle tâche paraît sans attendre la réponse 202.
  const status = useQuery({
    queryKey: statusKey,
    queryFn: () => api.getCollectStatus(spaceId as string, branchId as string, slug),
    enabled: ready,
    retry: false,
    refetchInterval: (q) => (q.state.data?.state === 'running' || waiting ? POLL_MS : false),
  })
  // Le serveur garde une heure l'état de la dernière tâche, avancement et erreur compris, et
  // la première interrogation peut précéder la création de la nouvelle : tant que le POST
  // attend, un état qui porte encore le début connu au clic est celui d'avant. On montre
  // alors « en cours, avancement inconnu ». Comparaison au `started_at` d'avant plutôt qu'à
  // l'heure du clic : l'horloge du navigateur n'est pas celle du serveur.
  // Une tâche déjà en cours au clic (« Recollecter » pendant une collecte) est celle que le
  // serveur rend : son avancement reste affiché.
  const stale =
    waiting &&
    status.data?.state !== 'running' &&
    (status.data?.started_at ?? null) === launched?.previousStartedAt
  const job: CollectJobStatus | undefined = stale ? { state: 'running' } : status.data

  const state = job?.state ?? 'idle'
  // Fin de collecte : le brouillon a pu changer (passe de validation demandée).
  const previous = useRef(state)
  useEffect(() => {
    if (previous.current === 'running' && state !== 'running') {
      void queryClient.invalidateQueries({ queryKey: ['draft'] })
      refreshWatchSignals(queryClient)
      if (state === 'done') refreshRawLayer(queryClient)
    }
    previous.current = state
  }, [state, queryClient])

  // Arrêt (décision de Gael, ticket 3abe7ca7) : la réponse porte l'état final de la tâche,
  // rangé sous la source visée au clic (variables, comme pour `start`).
  const stopper = useMutation({
    mutationFn: (target: { spaceId: string; branchId: string; slug: string }) =>
      api.stopCollect(target.spaceId, target.branchId, target.slug),
    onSuccess: (r, target) => {
      queryClient.setQueryData<CollectJobStatus>(['collect-status', target.spaceId, target.branchId, target.slug], r)
    },
  })
  const stopTarget = stopper.variables
  const stopMine =
    stopTarget !== undefined &&
    stopTarget.spaceId === spaceId &&
    stopTarget.branchId === branchId &&
    stopTarget.slug === slug

  const report: CollectReport | null = state === 'done' ? (job?.report ?? null) : null
  const messages: string[] =
    mine && start.isError
      ? errorMessages(t, start.error)
      : stopMine && stopper.isError && state === 'running'
        ? errorMessages(t, stopper.error)
        : state === 'failed' && job?.error
          ? [translateError(t, job.error)]
          : []
  return {
    start: (force: boolean) => {
      if (!ready) return
      start.mutate({
        spaceId: spaceId as string,
        branchId: branchId as string,
        slug,
        force,
        previousStartedAt: status.data?.started_at ?? null,
      })
    },
    stop: () => {
      if (!ready) return
      stopper.mutate({ spaceId: spaceId as string, branchId: branchId as string, slug })
    },
    stopping: stopMine && stopper.isPending,
    running: waiting || state === 'running',
    startedAt: job?.started_at ?? null,
    progress: job?.progress ?? null,
    state,
    report,
    messages,
  }
}
