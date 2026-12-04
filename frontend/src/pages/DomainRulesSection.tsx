import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DomainRules, TeamSpaceAccess } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Section « Arrivée des nouveaux comptes » de la page Inscriptions (epic 0b93ce3a,
// ticket 462a6bf1). Gael, 04/12/2026 : « ton domaine c'est ça, tu as accès à cet espace en
// lecteur ou en contributeur ; c'est le paramétrage par défaut pour les nouveaux
// arrivants ». Une règle « domaine → équipe » : l'équipe porte les accès aux espaces ;
// la section les montre pour que l'administrateur voie l'effet de la règle. Elle a son
// propre bouton d'enregistrement (sa propre route, enregistrée à part des Inscriptions).

type Row = { domain: string; team_id: string }

function rowsOf(data: DomainRules): Row[] {
  return data.rules.map((r) => ({ domain: r.domain, team_id: r.team_id }))
}

function bareDomain(value: string): string {
  return value.trim().toLowerCase().replace(/^@/, '')
}

export function DomainRulesSection({ readOnly, allowedDomains }: { readOnly: boolean; allowedDomains: string[] }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ['signup-domain-rules'], queryFn: api.getDomainRules })
  const [rows, setRows] = useState<Row[] | null>(null)
  const [shown, setShown] = useState<DomainRules | null>(null)
  if (query.data && query.data !== shown) {
    setShown(query.data)
    setRows(rowsOf(query.data))
  }
  const [notice, setNotice] = useState('')
  const save = useMutation({
    mutationFn: () => api.saveDomainRules(rows!.filter((r) => r.domain.trim() && r.team_id)),
    onSuccess: (saved) => {
      queryClient.setQueryData(['signup-domain-rules'], saved)
      setNotice(t('domainRulesSaved'))
    },
  })
  const data = query.data
  const dirty = Boolean(rows && data && JSON.stringify(rows) !== JSON.stringify(rowsOf(data)))
  // Une ligne à moitié remplie (domaine sans équipe ou l'inverse) n'est pas envoyée.
  const incomplete = (rows ?? []).some((r) => Boolean(r.domain.trim()) !== Boolean(r.team_id))
  const change = (index: number, patch: Partial<Row>) =>
    setRows((list) => (list ? list.map((r, i) => (i === index ? { ...r, ...patch } : r)) : list))
  const accessOf = (teamId: string): TeamSpaceAccess[] =>
    data?.teams.find((team) => team.id === teamId)?.spaces ?? []
  const errors = query.error ? errorMessages(t, query.error) : save.error ? errorMessages(t, save.error) : []

  return (
    <section className="panel stack" aria-label={t('domainRulesSection')}>
      <h2 className="carto-detail-title">{t('domainRulesSection')}</h2>
      <p className="muted small">{t('domainRulesIntro')}</p>
      <ErrorList messages={errors} />
      {notice && !save.error && !dirty ? <p role="status" className="info-note">{notice}</p> : null}
      {rows && data ? (
        <>
          {rows.length === 0 ? <div className="empty-note">{t('domainRulesEmpty')}</div> : null}
          {rows.length > 0 ? (
            <ul className="list-plain stack">
              {rows.map((row, index) => {
                const access = accessOf(row.team_id)
                const domain = bareDomain(row.domain)
                // Une règle hors des domaines permis ne sert jamais à l'inscription ; elle
                // n'est pas refusée : elle servira à la première connexion OIDC (ticket 2).
                const outside = Boolean(domain) && allowedDomains.length > 0 && !allowedDomains.includes(domain)
                return (
                  <li key={index} className="stack stack-tight" data-testid="domain-rule">
                    <div className="row">
                      <input
                        className="input"
                        aria-label={t('domainRulesDomain')}
                        placeholder="exemple.fr"
                        value={row.domain}
                        disabled={readOnly}
                        onChange={(e) => change(index, { domain: e.target.value })}
                      />
                      <span aria-hidden="true">→</span>
                      <select
                        className="select"
                        aria-label={t('domainRulesTeam')}
                        value={row.team_id}
                        disabled={readOnly}
                        onChange={(e) => change(index, { team_id: e.target.value })}
                      >
                        <option value="">{t('domainRulesTeamNone')}</option>
                        {data.teams.map((team) => (
                          <option key={team.id} value={team.id}>
                            {team.name}
                          </option>
                        ))}
                      </select>
                      {!readOnly ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          aria-label={t('domainRulesRemoveFor', { domain: row.domain || '…' })}
                          onClick={() => setRows((list) => (list ? list.filter((_, i) => i !== index) : list))}
                        >
                          {t('domainRulesRemove')}
                        </button>
                      ) : null}
                    </div>
                    {row.team_id ? (
                      <span className="field-hint">
                        {access.length > 0
                          ? t('domainRulesGives', {
                              access: access.map((a) => t('domainRulesAccess', { space: a.space, profile: a.profile })).join(', '),
                            })
                          : t('domainRulesGivesNothing')}
                      </span>
                    ) : null}
                    {outside ? (
                      <span className="carto-model-warn small" role="note">
                        {t('domainRulesOutsideAllowed', { domain })}
                      </span>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          ) : null}
          {!readOnly ? (
            <div className="row">
              <button
                type="button"
                className="btn"
                onClick={() => setRows((list) => [...(list ?? []), { domain: '', team_id: '' }])}
              >
                {t('domainRulesAdd')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={save.isPending}
                busyText={t('mailSaveBusy')}
                disabled={!dirty || incomplete}
                onClick={() => {
                  setNotice('')
                  save.mutate()
                }}
              >
                {t('domainRulesSave')}
              </BusyButton>
              {dirty ? (
                <button type="button" className="btn" onClick={() => setRows(rowsOf(data))}>
                  {t('cancel')}
                </button>
              ) : null}
              {incomplete ? <span className="muted small">{t('domainRulesIncomplete')}</span> : null}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
