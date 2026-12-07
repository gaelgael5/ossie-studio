import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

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
  const [chosen, setChosen] = useState(contract.domain)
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
    mutationFn: () => api.moveContrat(spaceId, branchId, contract.key, chosen),
    onSuccess: async (saved) => {
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      // L'ancien domaine ne liste plus le contrat, le nouveau oui : tout se relit.
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  const dirty = chosen !== contract.domain
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDomain')}>
      <h2 className="panel-label">{t('contratDomain')}</h2>
      <div className="row">
        <select
          className="input"
          aria-label={t('contratDomain')}
          value={chosen}
          disabled={!editable || save.isPending}
          onChange={(e) => {
            setChosen(e.target.value)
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
              onClick={() => save.mutate()}
            >
              {t('refSave')}
            </BusyButton>
            <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setChosen(contract.domain)}>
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
