import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDomain, ContratDomainLink } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Liens d'un domaine de contrats (Gael, 07/12/2026 : « sur un domaine on doit être capable
// de référencer des liens URL, ex. pour référencer le portail dev du groupe »). Rangés
// dans `contrats/<domaine>.yaml` ; le serveur n'accepte que des adresses http(s), un
// libellé vide prend l'adresse. Toute la liste s'enregistre d'un coup.

export function DomainLinksSection({
  spaceId,
  branchId,
  domain,
  editable,
}: {
  spaceId: string
  branchId: string
  domain: ContratDomain
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const links = domain.links ?? []
  // Les lignes en cours de saisie ; null : lecture.
  const [rows, setRows] = useState<ContratDomainLink[] | null>(null)
  const save = useMutation({
    mutationFn: (next: ContratDomainLink[]) => api.saveContratDomainLinks(spaceId, branchId, domain.slug, next),
    onSuccess: async () => {
      setRows(null)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  const update = (index: number, patch: Partial<ContratDomainLink>) =>
    setRows((current) => (current ?? []).map((row, i) => (i === index ? { ...row, ...patch } : row)))
  // Une ligne laissée vide n'est pas un lien : écartée à l'enregistrement.
  const filled = (rows ?? []).filter((row) => row.label.trim() || row.url.trim())
  if (!editable && links.length === 0) return null
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDomainLinks')}>
      <h2 className="panel-label">{t('contratDomainLinks')}</h2>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {rows === null ? (
        <>
          {links.length === 0 ? <p className="muted">{t('contratDomainLinksNone')}</p> : null}
          {links.length > 0 ? (
            <ul className="domain-links">
              {links.map((link) => (
                <li key={`${link.url}-${link.label}`}>
                  <a href={link.url} target="_blank" rel="noopener noreferrer">
                    {link.label}
                  </a>
                  {link.label !== link.url ? <span className="muted small mono"> {link.url}</span> : null}
                </li>
              ))}
            </ul>
          ) : null}
          {editable ? (
            <div className="row">
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setRows(links.length > 0 ? links : [{ label: '', url: '' }])}
              >
                {links.length > 0 ? t('contratDomainLinksEdit') : t('contratDomainLinksAdd')}
              </button>
            </div>
          ) : null}
        </>
      ) : (
        <form
          className="stack stack-tight"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate(filled.map((row) => ({ label: row.label.trim(), url: row.url.trim() })))
          }}
        >
          {rows.map((row, index) => (
            <div key={index} className="domain-link-row">
              <input
                className="input"
                aria-label={t('contratDomainLinkLabel', { n: index + 1 })}
                placeholder={t('contratDomainLinkLabelPlaceholder')}
                value={row.label}
                onChange={(e) => update(index, { label: e.target.value })}
              />
              <input
                className="input mono"
                type="url"
                aria-label={t('contratDomainLinkUrl', { n: index + 1 })}
                placeholder="https://"
                value={row.url}
                onChange={(e) => update(index, { url: e.target.value })}
              />
              <button
                type="button"
                className="btn btn-sm"
                aria-label={t('contratDomainLinkRemove', { n: index + 1 })}
                onClick={() => setRows((current) => (current ?? []).filter((_, i) => i !== index))}
              >
                ×
              </button>
            </div>
          ))}
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setRows((current) => [...(current ?? []), { label: '', url: '' }])}>
              {t('contratDomainLinkNew')}
            </button>
          </div>
          <div className="row">
            <BusyButton type="submit" className="btn btn-primary btn-sm" busy={save.isPending} busyText={t('contratSaving')}>
              {t('contratDescriptionSave')}
            </BusyButton>
            <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setRows(null)}>
              {t('cancelEdit')}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
