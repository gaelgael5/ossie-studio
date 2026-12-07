import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { slugify } from '../slug'

// Domaine d'un contrat (Gael, 07/12/2026) : un libellé libre propre aux contrats, sans lien
// avec les domaines des modèles, obligatoire. Il préfixe le nom des fichiers du contrat
// (`contrats/<domaine>.<clé>.*`, comme les datasets) : le changer renomme tous ses fichiers,
// d'où la confirmation avant d'enregistrer.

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
  // null : pas en cours de changement ; sinon le libellé saisi.
  const [editing, setEditing] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  // Les domaines présents, proposés à la saisie : la liste des contrats les donne (même cache).
  const list = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
    enabled: editing !== null,
  })
  const next = slugify(editing ?? '')
  const save = useMutation({
    mutationFn: () => api.moveContrat(spaceId, branchId, contract.key, next),
    onSuccess: async (saved) => {
      setEditing(null)
      setConfirming(false)
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  const close = () => {
    setEditing(null)
    setConfirming(false)
    save.reset()
  }
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDomain')}>
      <h2 className="panel-label">{t('contratDomain')}</h2>
      {editing === null ? (
        <div className="row">
          <span className="badge">{contract.domain}</span>
          {editable ? (
            <button type="button" className="btn btn-sm" onClick={() => setEditing(contract.domain)}>
              {t('contratDomainChange')}
            </button>
          ) : null}
        </div>
      ) : (
        <form
          className="stack stack-tight"
          onSubmit={(e) => {
            e.preventDefault()
            if (next && next !== contract.domain) setConfirming(true)
          }}
        >
          <div className="row">
            <input
              className="input"
              aria-label={t('contratDomainNew')}
              list="contrat-domain-change"
              value={editing}
              onChange={(e) => {
                setEditing(e.target.value)
                setConfirming(false)
              }}
              autoFocus
            />
            <datalist id="contrat-domain-change">
              {(list.data?.domains ?? []).map((d) => (
                <option key={d} value={d} />
              ))}
            </datalist>
            {!confirming ? (
              <button type="submit" className="btn btn-sm" disabled={!next || next === contract.domain}>
                {t('contratDomainMove')}
              </button>
            ) : null}
            <button type="button" className="btn btn-sm" onClick={close}>
              {t('cancelEdit')}
            </button>
          </div>
          <span className="muted small">
            {next ? t('contratDomainHelp', { domain: next }) : t('contratDomainRequired')}
          </span>
          {confirming ? (
            <div className="row" role="alert">
              <span>{t('contratDomainConfirm', { from: contract.domain, to: next })}</span>
              <BusyButton
                type="button"
                className="btn btn-primary btn-sm"
                busy={save.isPending}
                busyText={t('contratSaving')}
                onClick={() => save.mutate()}
              >
                {t('contratDomainConfirmButton')}
              </BusyButton>
            </div>
          ) : null}
          <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        </form>
      )}
    </section>
  )
}
