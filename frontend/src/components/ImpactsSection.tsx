import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from './ErrorList'
import { MergeDialog } from './MergeDialog'

/** Lecture des impacts du brouillon : la section, et le lien qui y mène sur la page Publier. */
export function impactsQuery(spaceId: string, branchId: string) {
  return {
    queryKey: ['impacts', spaceId, branchId],
    queryFn: () => api.draftImpacts(spaceId, branchId),
  }
}

// Impacts du brouillon : les objets hors brouillon qui lisent un objet que j'ai
// modifié. Ça ne se corrige pas tout seul : je corrige l'objet (il entre dans
// mon brouillon) ou je le marque « vérifié ». Tant qu'il en reste, la
// publication est bloquée.
export function ImpactsSection({
  spaceId,
  branchId,
  id,
}: {
  spaceId: string
  branchId: string
  /** Pour y mener par un lien. */
  id?: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [opened, setOpened] = useState<string | null>(null)
  const [messages, setMessages] = useState<string[]>([])
  const impacts = useQuery(impactsQuery(spaceId, branchId))
  const verify = useMutation({
    mutationFn: (path: string) => api.verifyImpact(spaceId, branchId, path),
    // L'état de publication est relu aussi (ticket b77bcb5b) : la raison `impacts_pending`
    // en vient, et sa clé porte un tampon de validation qu'une vérification ne fait pas
    // bouger — « Publier » restait inactif. Préfixe sans tampon ; sans page Publier ouverte,
    // aucune requête ne correspond et rien ne part. Pas de relecture périodique : coûteuse.
    onSuccess: () =>
      Promise.all(
        ['impacts', 'readiness', 'publication-state'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key, spaceId, branchId] }),
        ),
      ),
    onError: (err) => setMessages(errorMessages(t, err)),
  })
  const list = impacts.data?.impacts ?? []
  if (list.length === 0) return null
  return (
    <div id={id} className="stack stack-tight">
      <p className="panel-label">{t('impactsTitle', { count: impacts.data?.pending ?? 0 })}</p>
      <ErrorList messages={messages} />
      <ul className="list-plain stack stack-tight">
        {list.map((i) => (
          <li key={i.path} className="row">
            <code>{i.path}</code>
            <span className="muted small">{t('impactReads', { reads: i.reads.join(', ') })}</span>
            {i.verified ? (
              <span className="text-ok">{t('impactVerified')}</span>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => verify.mutate(i.path)}>
                {t('impactMarkVerified')}
              </button>
            )}
            <button type="button" className="btn btn-sm" onClick={() => setOpened(i.reads[0] ?? null)}>
              {t('impactSeeChange')}
            </button>
          </li>
        ))}
      </ul>
      {opened ? <MergeDialog spaceId={spaceId} branchId={branchId} path={opened} onClose={() => setOpened(null)} /> : null}
    </div>
  )
}
