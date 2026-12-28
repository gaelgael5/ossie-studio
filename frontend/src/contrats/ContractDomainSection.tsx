import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { useFieldEdit } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'

// Domaine d'un contrat (Gael, 07/12/2026) : « Quand on rentre dans un contrat on voit le
// domaine sous forme de liste déroulante. On peut choisir un autre domaine. Dans ce cas à
// l'enregistrement le contrat change de domaine. » La fiche n'a pas de bouton Enregistrer
// commun (chaque section enregistre la sienne, comme le propriétaire) : un autre choix fait
// paraître « Enregistrer » ici, et le déplacement part à ce clic, pas à la sélection. Le
// domaine préfixe le nom des fichiers (`contrats/<domaine>.<clé>.*`) : le changer les renomme.

export function ContractDomainSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Tant que la personne n'a rien choisi, la liste montre le domaine relu : un déplacement fait
  // ailleurs ne fait pas paraître « Enregistrer » (cause C, ticket 133374a1).
  const chosen = useFieldEdit(contract.domain)
  // Les domaines de l'espace : la liste des contrats les donne (même cache que l'écran Contrats).
  const list = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  const domains = list.data?.domains ?? []
  // Le domaine courant figure toujours, même avant que la liste soit lue.
  const options = domains.some((d) => d.slug === contract.domain)
    ? domains
    : [{ slug: contract.domain, label: contract.domain_label ?? contract.domain, contracts: 1 }, ...domains]
  const save = useMutation({
    mutationFn: (sent: { value: string }) => api.moveContrat(spaceId, branchId, contract.key, sent.value),
    onSuccess: async (saved, sent) => {
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      chosen.settle(sent)
      // L'ancien domaine ne liste plus le contrat, le nouveau oui : tout se relit.
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  const dirty = chosen.dirty
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : quitter la fiche
  // avec un autre domaine choisi mais pas enregistré le demande.
  useUnsaved(
    'contrat-domain',
    { label: t('contratDomain'), dirty: editable && dirty, saveable: true },
    () => save.mutateAsync(chosen.sending()),
    chosen.discard,
  )
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDomain')}>
      <h2 className="panel-label">{t('contratDomain')}</h2>
      <div className="row">
        <select
          className="input"
          aria-label={t('contratDomain')}
          value={chosen.value}
          disabled={!editable || save.isPending}
          onChange={(e) => {
            chosen.set(e.target.value)
            save.reset()
          }}
        >
          {options.map((d) => (
            <option key={d.slug} value={d.slug}>
              {d.label}
            </option>
          ))}
        </select>
        {editable && dirty ? (
          <>
            <BusyButton
              type="button"
              className="btn btn-sm btn-primary"
              busy={save.isPending}
              busyText={t('refSaveBusy')}
              onClick={() => save.mutate(chosen.sending())}
            >
              {t('refSave')}
            </BusyButton>
            <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={chosen.discard}>
              {t('cancelEdit')}
            </button>
          </>
        ) : null}
      </div>
      {editable && dirty ? <span className="muted small">{t('contratDomainMoveHint')}</span> : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
    </section>
  )
}
